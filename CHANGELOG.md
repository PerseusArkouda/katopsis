# Changelog

All notable changes to Katopsis are documented in this file.

## [0.8.2] - 2026-12-22

### Fixed
- **`--format json` Default Output (`cli.py`):** `katopsis scan <repo> --format json` without explicit `-o/--output` now writes JSON directly to `stdout` instead of silently creating `AI_CODEBASE_MAP.md` inside the scanned repository. Explicit `--output <path>` still writes to that path.
- **Route-Substring Hijack in `--focus` (`slicer.py`):** Restricted `tier1` in `find_focus_seeds()` to exact path, stem, symbol, or route-path matches, and combined filename/symbol substring matches with route substring matches in `tier2` so route URLs (e.g. in `routes/web.php`) no longer hide matching controllers and services.
- **`composer.json` Array Script Formatting (`stack.py`):** Joined list-valued Composer scripts (e.g. Laravel `composer dev` / `composer test`) cleanly with `" && "` instead of printing Python list `repr()`.
- **3-Decimal Score Precision (`scoring.py`):** Added `ndigits` parameter to `_stats()` (`ndigits=4` for `score_stats`) and formatted per-task scores with `:.3f` so values like `0.875` and `0.725` render accurately instead of banker-rounding to `0.880` / `0.720`.

### Changed
- **Default Focus Budget Cap & Omission Hint (`budget.py`, `engine.py`, `slicer.py`, `models.py`, `renderer.py`):** Added `DEFAULT_FOCUS_BUDGET_TOKENS = 4_500` when `--focus` is used without an explicit `--budget`, deterministic priority ranking and `max_files = max(15, effective_budget // 180)` capping (production seeds > production neighbors > non-prod seeds > non-prod neighbors), `focus_omitted_count` on `CodebaseMap`, and an explicit `+M more matches omitted; narrow --focus or pass --budget` notice. Explicit `--budget` overrides the default cap.
- **Neutral Routing-Hint Arm B Prompt (`harness.py`, `runners.py`, `scoring.py`):** Reframed the benchmark Arm B prompt and methodology text as a routing index (not a substitute for missing files), instructing the agent to check the live repo with read-only tools when needed items are absent, look stale, or require line-level detail.
- **GitHub Actions Resilience & Node 24 Upgrade (`ci.yml`, `release.yml`):** Switched `macos-latest` to `macos-15`, upgraded Node 20 actions to Node 24 majors (`actions/checkout@v7`, `actions/setup-python@v7`, `actions/upload-artifact@v7`, `actions/download-artifact@v8`, `softprops/action-gh-release@v3`), and added `workflow_dispatch` inputs (`macos_only`, `tag`) with fail-fast tag validation so a macOS-only retry can attach `katopsis-macos-arm64.tar.gz` to an existing release without re-running `verify`, Windows/Linux builds, `publish`, or `publish-pypi`.

## [0.8.1] - 2026-12-22

### Changed
- **Routing-Hint Playbook:** Reworded `format_agent_rules()`, `AGENT_RULE_LINE`, the `Agent Usage:` header in `renderer.py`, UI hints/locales (`en.json`, `el.json`), `README.md`, `docs/USER_GUIDE.md`, and `AGENTS.md` so `AI_CODEBASE_MAP.md` acts as an optional deterministic routing index read once for broad orientation, skipped for known-file edits, and not reloaded on every turn or in subagents.
- **Clearer CLI Hints:** Separated `--workspaces` (`katopsis scan . --workspaces`) from `--focus` / `--stdout` and clarified `Refresh before committing (if no git hook)` to avoid duplicate scans.
- **Release & CI Resilience:** Added `fail-fast: false` to the `ci.yml` matrix and decoupled the macOS binary build (`build-macos-binary`, `continue-on-error: true`) from the GitHub Release `publish` job so hosted macOS runner capacity cancellations cannot block releases or PyPI publishing.

### Fixed
- **Portable `katopsis` in Committed Project Rules:** `init_project()` (`1-Click Auto-Setup` / `katopsis init`) now always writes portable `katopsis` into `AGENTS.md` / `CLAUDE.md` while keeping explicit/local binary paths strictly in `.git/hooks/pre-commit`. Added an optional hidden-by-default UI toggle in `Copy Agent Rules` (`agent_rules_snippet_local`) for standalone/off-`PATH` binaries when writing personal global rules.

## [0.8.0] - 2026-12-22

### Added
- **Nested Agent Rules & Codex 32 KiB Chain Warning:** `StackInfo` and Section 1 now index root `AGENTS.override.md`, `.github/copilot-instructions.md`, and nested `AGENTS.md` / `AGENTS.override.md` / `CLAUDE.md` / `GEMINI.md` files (capped at top 8 + `(+M more)`, excluding test/fixture and auxiliary dirs, never reading global user files). Warns strictly on Codex root-to-dir chains exceeding 32,768 bytes, where `AGENTS.override.md` replaces `AGENTS.md` at the same level.
- **Benchmark Runner Metadata (`resolved_model`, `--effort`, `cli_version`):** API runners capture the resolved response model/version; CLI runners (`agy-cli`, `codex-cli`, `claude-cli`) pass `--effort` only when explicitly specified, probe `<cli> --version` with a 5s timeout fallback, and read strictly `model` and `model_reasoning_effort` from `~/.codex/config.toml` when omitted.
- **Tokens & Cost per Passed Task:** Reports always include `uncached_tokens_per_passed_task` (with `n/a (0 passed)` guard). Optional `--price-input`, `--price-cached` (defaults to `--price-input` when omitted; explicit `0` supported), and `--price-output` flags compute `cost_usd`, `cost_per_passed_task_usd`, and `cost_per_score_point_usd` without double-charging cached tokens, preserving `cached_defaulted_to_input` on re-aggregation.
- **Staleness Mode (`--stale-ref <git-ref>`):** Generates Arm B maps from a read-only `git archive` snapshot in a temp directory (never modifying `.git/worktrees`) while running both arms on live `HEAD`. Reports `git diff -M` drift counts (including renames `R*`), affected `expected_files`, dirty tree status, and `git_context_omitted: true` (file paths stripped in `--anonymize` mode).
- **Large-Repo Tips (CLI & UI):** Prints a calm `Tip:` to `stderr` only for interactive TTY `katopsis scan` runs on `hierarchical` / `>=1,000` file repos without `--focus` (never on hooks, CI, `--stdout`, or `--format json`). Added matching localized hints (`en.json`, `el.json`) in the UI Snapshot and A/B Benchmark setup.

### Fixed
- **Focus Seed Precision:** Added `.agents`, `.agent`, `.claude`, `.cursor`, and `.codex` to `AUXILIARY_DIRS` and excluded documentation extensions (`DOC_EXTENSIONS`) from `prod_files` in `find_focus_seeds()`, preventing markdown docs from hijacking `tier1` matches over source code (still reachable in `tier4` fallback).
- **Anthropic & `claude-cli` Cached Token Normalization:** Added `cache_creation_input_tokens` and `cache_read_input_tokens` to `input_tokens` in `AnthropicRunner` and `ClaudeCliRunner`, preventing double-subtraction of cached tokens in `scoring.py` and `cost_usd`.
- **Packaging Metadata:** Migrated `pyproject.toml` to SPDX `license = "MIT"` with `setuptools>=77.0` and removed the deprecated license classifier.
- **POSIX Determinism in `stack.py`:** Switched nested rules and Codex chain path helpers to explicit `posixpath.basename` / `posixpath.dirname`.

### Changed
- **README Benchmark Refresh:** Debloated `README.md`, added compact emoji status indicators with zero horizontal scrolling, documented local `qwen/qwen3.5-9b` (`Q4_K_M`, 32K ctx) results, and labelled the FastAPI local 32K trade-off honestly as `MIXED`.

## [0.7.3] - 2026-12-22

### Fixed
- **Embed Resolved Binary Path in `1-Click Auto-Setup` (`katopsis init`):** `init_project()` now passes `executable or resolve_katopsis_executable()` into `ensure_agent_instruction()`, so AI agents immediately get the exact local binary path (for example, a standalone `katopsis.exe` on Desktop or inside a virtualenv) in `AGENTS.md` / `CLAUDE.md` even when `katopsis` is not on `PATH`.

## [0.7.2] - 2026-12-21

### Performance
- **Faster Cold Scans (100% Byte-Identical Output):** Eliminated redundant second disk reads in `engine.py`, avoided redundant Python AST and comment-masking parses in `schemas.py` via zero-false-negative language and keyword pre-filters, collapsed double `is_file()` + `stat()` syscalls into a single `os.stat()` in `discovery.py`, and skipped GIL-contended `ThreadPoolExecutor` overhead when file contents are already preloaded in memory.

### Fixed
- **PyPI Badge Cache Refresh:** Updated the PyPI shields.io badge URL in `README.md` with explicit `.svg?color=blue` styling to bust stale CDN caches.

## [0.7.1] - 2026-12-21

### Added
- **`katopsis ui --network-access`** (closes [#3](https://github.com/PerseusArkouda/katopsis/issues/3)): Expose the UI on a trusted LAN, VPN, or Tailscale network without remote desktop. Binds to `0.0.0.0` in headless mode (does not auto-open a browser on the remote machine), prints both local and LAN URLs with a security warning, and allows remote access via LAN IP, Tailscale hostname, or reverse proxy.
- **Automated Release Notes Pipeline:** Added `CHANGELOG.md` extraction in `.github/workflows/release.yml` and `.github/release.yml` categories so every `v*` tag automatically publishes curated GitHub Release notes alongside the generated changelog link.
- **PyPI Distribution Support:** Added PyPI Trusted Publishing (`publish-pypi`) in `release.yml`, `[project.urls]` metadata in `pyproject.toml`, and `uvx` / `pipx` / `pip` Quick Start instructions in `README.md`.

### Fixed
- **Remote `Host` / `Origin` `403 Forbidden`:** Binding with `--host 0.0.0.0` previously rejected non-localhost `Host` headers. Network mode now accepts valid LAN/Tailscale/proxy `Host` headers while strictly enforcing same-origin (`Origin` matches `Host`), `Sec-Fetch-Site`, and `X-Katopsis-Token` CSRF protection. Default localhost mode stays locked to `127.0.0.1`.
- **Remote Folder Picker UX:** Calling `/api/pick-folder` from a non-loopback client now returns a clear message instructing you to type or paste the server path instead of attempting to open a native OS dialog on the remote host, and the UI surfaces server error messages directly in the status bar.

### Security
- Use `--network-access` only on a trusted LAN, VPN, or Tailscale network.

## [0.7.0] - 2026-12-21

### Added
- **Exact File-to-File Dependency Edges in `AI_CODEBASE_MAP.md`:** Section 5 renders direct production `imports:` and `used by:` lists on Core Dependency Hubs, adds `Focus Dependency Graph (exact imports)` in Focus Mode, and adds `Key File Dependencies (Entry Points & Routes)` in Full Map mode.
- **Tiered Precision Focus Slicing:** `find_focus_seeds()` ranks exact paths, filename stems, exact symbol names, and route paths ahead of broad signature substring matches.
- **Agent-Native Playbook & `Copy Agent Rules`:** Added a compact 1-line `Agent Usage` directive in `AI_CODEBASE_MAP.md`, upgraded `katopsis init` / `1-Click Auto-Setup` to a 4-bullet playbook (`--focus`, `diff`, `check`, `scan`), and added a `Copy Agent Rules` button in the UI pre-filled with your local CLI path.
- **Zero-Dependency Paired A/B Benchmark Suite (CLI + UI):** Supports Gemini API, OpenAI / Compatible endpoints, Anthropic API, Antigravity CLI (`agy-cli`), Claude Code CLI (`claude-cli`), Codex CLI (`codex-cli`), and Offline Mock, with 1 to 5 runs per task, live progress, visual charts, Arm A map isolation for CLI runners, self-contained AI-ready reports, `Efficiency (Score / 1K Uncached)`, and encrypted local key storage (DPAPI / authenticated POSIX keystore).
- **Production-Focused Budgeting:** Excluded auxiliary docs, examples, tutorials, and benchmark folders from effective file counts, detail tiers, and hub rankings.
- **UI Upgrades:** Moved Focus Slice into Advanced Options, added an in-app Drop-in Language Editor, per-project preferences persistence, reliable last-project persistence, saved window dimensions, and custom scrollbars.
