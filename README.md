<div align="center">

<img src="https://raw.githubusercontent.com/PerseusArkouda/katopsis/main/docs/assets/icon.svg" alt="Katopsis icon" width="72" height="72" />

# Katopsis

**Deterministic, zero-dependency codebase context mapper for AI coding agents.**

Generates a compact, ground-truth `AI_CODEBASE_MAP.md` offline, via CLI or built-in standalone local UI.

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![Zero Dependencies](https://img.shields.io/badge/dependencies-0-brightgreen.svg)](#why-katopsis)
[![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey.svg)](LICENSE)
[![Latest Release](https://img.shields.io/github/v/release/PerseusArkouda/katopsis)](https://github.com/PerseusArkouda/katopsis/releases/latest)
[![PyPI](https://img.shields.io/pypi/v/katopsis.svg?color=blue)](https://pypi.org/project/katopsis/)

</div>

---

Katopsis scans any repository (**Python, TypeScript/JS, PHP/Laravel, Flutter/Dart, Go, Rust, Java/Kotlin, C#, C/C++, Ruby, SQL, GraphQL, Protobuf**) and builds an architectural blueprint directly from your files on disk, so AI coding agents immediately know where everything lives, how modules connect, and which commands are verified without burning context window reading files one by one.

### Verified Paired A/B Benchmark Results

All 8 runs below scored **NET POSITIVE** on read-only codebase-comprehension tasks (**onboarding, blast-radius impact, end-to-end route/dependency tracing, and symbol localization**, not code edits) using **cold scans** (cache off), **isolated Arm A** (naked agent cannot read `AI_CODEBASE_MAP.md`), and **100% of map prep time and map tokens billed to Arm B**:

| Repository | Runner & Mode | Uncached | Wall Time | Tools | Score (A→B) |
| :--- | :--- | ---: | ---: | ---: | ---: |
| **2,418 files / 263K LOC** | `agy-cli` · Focus\* | **-82.8%** | **-72.1%** | **-96.5%** | `0.89→1.00` |
| **2,418 files / 263K LOC** | `codex-cli` · Focus\* | **-11.6%** | **-61.4%** | **-100%** | `0.73→0.98` |
| **FastAPI (3,055 files)** | `gemini-3.1-flash-lite` · Full | **-46.8%** | **-51.7%** | **-82.1%** | `0.45→0.91` |
| **FastAPI (3,055 files)** | `gemini-3.1-flash-lite` · Focus | **-62.8%** | **-68.9%** | **-100%** | `0.45→0.91` |
| **FastAPI (3,055 files)** | `qwen3.5-9b` (local) · Focus\*† | **-43.9%** | `+71.8%` | **-46.2%** | `0.00→0.45` |
| **Katopsis (76 files)** | `codex-cli` · Full | **-0.3%** | **-45.9%** | **-85.7%** | `0.73→0.84` |
| **Katopsis (79 files)** | `qwen3.5-9b` (local) · Full‡ | **-75.9%** | **-67.4%** | **-89.6%** | `0.11→0.41` |
| **Katopsis (79 files)** | `qwen3.5-9b` (local) · Focus‡ | **-84.2%** | **-51.3%** | **-94.0%** | `0.00→0.59` |

On FastAPI (3,055 files), Full Map increased total tokens **`+39.0%`** (while cutting uncached tokens `-46.8%` and doubling score `0.45→0.91`), whereas `--focus` cut total tokens **`-60.4%`** and uncached tokens `-62.8%` at the same `0.91` score.

<details>
<summary><strong>Total tokens, pass rates, runs/task &amp; SHA-256 verification hashes</strong></summary>

- **2,418 files / 263K LOC (`agy-cli`, Focus\*, 3 runs/task):** Total tokens **-87.8%**, pass rate `75.0% -> 100.0%`, SHA-256 `2675710d822d`. Pure Full Map `auto_onboarding` subtask: `-92.5%` total tokens, `-86.3%` uncached, `-75.9%` wall time, score `0.56 -> 1.00`.
- **2,418 files / 263K LOC (`codex-cli`, Focus\*, 3 runs/task):** Total tokens **-74.7%**, pass rate `41.7% -> 100.0%`, SHA-256 `a75f509b901d`.
- **FastAPI, 3,055 files (`gemini-3.1-flash-lite`, Full Map, 1 run/task):** Total tokens `+39.0%`, uncached **-46.8%**, SHA-256 `1699adf7a00b`.
- **FastAPI, 3,055 files (`gemini-3.1-flash-lite`, Focus, 1 run/task):** Total tokens **-60.4%**, uncached **-62.8%**, SHA-256 `23c5e832045e`.
- **FastAPI, 3,055 files (`qwen/qwen3.5-9b` Q4_K_M local, Focus\*, 32K ctx, 1 run/task):** Total tokens **-43.9%** (median `116,266 -> 10,190`), wall time median `40.3s -> 31.3s`, pass rate `0.0% -> 50.0%`, SHA-256 `c816dcfb8689`. One task (`trace_route_registration_to_openapi`) looped 33 tool calls in Arm B (`203s`, skewing mean wall time). An earlier 4K-budget run on an 8K context window scored **NET NEGATIVE** (`0.20 -> 0.10`, SHA-256 `f9673c90115e`).
- **Katopsis, 76 files (`codex-cli`, Full Map, 1 run/task):** Total tokens **-46.1%**, pass rate `50.0% -> 75.0%`, SHA-256 `682170e6c140`.
- **Katopsis, 79 files (`qwen/qwen3.5-9b` Q4_K_M local, Full Map, 8K ctx, 1 run/task):** Total tokens **-75.9%**, pass rate `0.0% -> 25.0%`, SHA-256 `cf8799e4a381`.
- **Katopsis, 79 files (`qwen/qwen3.5-9b` Q4_K_M local, Focus, 8K ctx, 1 run/task):** Total tokens **-84.2%**, pass rate `0.0% -> 25.0%`, SHA-256 `c5250866d00d`.

</details>

*\*In the 263K-LOC and local FastAPI runs, `auto_onboarding` / `onboarding_fastapi_core` had no focus query and ran pure Full Map.*
*†Run prior to the focus-seed fix excluding `.agents`/doc files from `tier1` matches.*
*‡Run with an 8,192-token context limit on the local LM Studio server; 1 Arm B task (`trace_ui_scan_to_pipeline`) hit `exceed_context_size_error` after tool calls.*

> **Honest caveat:** Outcomes depend heavily on both the underlying model and the agent harness. Stronger frontier models and capable tool-using agents tend to gain much more than smaller local models. Measure net impact (including negative cases) on **your own** repository via the built-in **A/B Benchmark** UI tab or **[`benchmarks/README.md`](benchmarks/README.md)** (`--anonymize` supported for private/enterprise repos).

---

## Visual Local UI

Run `katopsis ui` (or double-click the standalone binary) to launch a clean standalone app window. Inspect your project, adjust token budgets, switch UI & AI response language, add drop-in translations with the built-in editor, manage recent projects, copy agent rules or a ready-to-paste AI prompt, explore dependency hubs visually, or run the optional paired A/B Benchmark tab. Core scanning is 100% offline.

![Katopsis Local UI: Codebase Map & Project Snapshot](https://raw.githubusercontent.com/PerseusArkouda/katopsis/main/docs/assets/ui-map.png)

<details>
<summary><strong>View Architecture &amp; Dependency Hubs Tab</strong></summary>
<br />

![Katopsis Local UI: Dependency Hubs & Layer Flow](https://raw.githubusercontent.com/PerseusArkouda/katopsis/main/docs/assets/ui-hubs.png)

</details>

---

## Why Katopsis?

- **100% Deterministic & Grounded:** Built via AST and static analysis directly from disk: zero LLM calls, zero hallucinations, byte-identical output for clean diffs.
- **Zero Required Dependencies:** Pure Python 3.10+ standard library core. Fast enough for pre-commit hooks, CI drift checks, and 2,000+ file monorepos.
- **Production-Focused Adaptive Token Budget:** Automatically scales detail (`full`, `balanced`, `hierarchical`), filters auxiliary docs/examples/tutorials from effective file counts and hub rankings, and collapses repeated versioned sibling files (e.g., `pane-v7..v20`) so critical source modules stay visible even under tight budgets.
- **Stack-, Route- & Graph-Aware:** Detects languages, frameworks, monorepo workspaces, verified scripts/commands, HTTP routes (FastAPI, Flask, Django, Express, Next.js App Router, Laravel, Spring, Gin, Axum, ASP.NET), data models/schemas, and production-only dependency hubs with **direct file-to-file `imports:` and `used by:` edges** (`tsconfig.json` aliases, PHP PSR-4, Dart `package:` imports, Python/JS/Rust/Go imports).
- **Tiered Precision Focus Slicing & Agent Playbook:** `--focus` ranks exact path/stem/symbol matches ahead of broad signatures, `AI_CODEBASE_MAP.md` embeds a compact `Agent Usage` line, and `katopsis init` / UI **Copy Agent Rules** give agents a concise playbook for on-demand `--focus`, `diff`, `check`, and `scan`.
- **Optional Paired A/B Benchmark Suite (CLI + UI):** Built-in harness to measure real token, wall-time, tool-call, and accuracy deltas against a naked agent on your own repos, with self-contained AI-ready reports and one-click anonymization (`SHA-256` hash). Core scanning never requires any API key.
- **Multi-Language UI & AI Response Directive:** Built-in English and Greek UI plus an in-app drop-in JSON Language Editor (copy/paste JSON + Save & Apply). Selecting a non-English language (or passing `--lang`) automatically embeds an `AI Response Language` directive in `AI_CODEBASE_MAP.md` so AI assistants reply in your language while keeping code identifiers verbatim.
- **Respects Your Rules:** Never modifies or replaces `AGENTS.md`, `CLAUDE.md`, or `.cursorrules`. Links to them at the top of the map as authoritative instructions.
- **Cross-Platform CLI + Standalone UI:** Works identically on Windows, macOS, and Linux, launching in a clean Chromium `--app` window (zero extra dependencies, automatic browser fallback) or via optional `--desktop` pywebview mode.

---

## Quick Start

### Option 1: Run or Install from PyPI (Fastest on macOS / Linux / Windows with Python 3.10+)

```bash
# Run instantly with uv (zero install)
uvx katopsis scan .
uvx katopsis ui

# Or install globally with pipx / pip
pipx install katopsis
pip install katopsis
```

### Option 2: Download Prebuilt Binaries (No Python Required)

Grab the latest archive for your OS from the **[GitHub Releases](https://github.com/PerseusArkouda/katopsis/releases/latest)** page:

- **Windows:** unzip `katopsis-windows-x64.zip` and double-click `katopsis.exe` to open the standalone UI (or run `katopsis.exe scan .` in PowerShell).
- **macOS:** extract `katopsis-macos-arm64.tar.gz`, clear the Gatekeeper quarantine flag once (`xattr -d com.apple.quarantine ./katopsis`), and run `./katopsis ui` (or double-click `katopsis`).
- **Linux:** extract `katopsis-linux-x64.tar.gz` and run `./katopsis ui` from a terminal.

### Option 3: Install from Source (Python 3.10+)

```bash
git clone https://github.com/PerseusArkouda/katopsis.git
cd katopsis
pip install -e .
```

*(Optional native pywebview window: `pip install -e ".[desktop]"`)*

---

## Usage

### Visual UI

```bash
katopsis ui              # Launch in a clean standalone app window (auto-falls back to browser)
katopsis ui --browser         # Launch in a regular browser tab
katopsis ui --network-access  # Serve on your local network / Tailscale (binds 0.0.0.0, headless)
katopsis ui --desktop         # Launch in a pywebview desktop window (requires .[desktop])
```

See the **[User Guide](docs/USER_GUIDE.md)** for a jargon-free walkthrough.

### Command Line & CI

```bash
# Show all commands and usage examples
katopsis help
katopsis help scan

# One-step setup: generate map, install pre-commit hook, and add AI agent rule
katopsis init .

# Generate AI_CODEBASE_MAP.md in the current project
katopsis scan .

# Focus slice: map only a specific subsystem/symbol/route + its neighbors
katopsis scan . --focus auth --hops 1

# Monorepo hierarchical maps: root index + per-workspace micro-maps
katopsis scan . --workspaces

# Diff / PR mode: changed files + upstream blast radius (great for code reviews)
katopsis diff . --base main

# Include an AI response language directive (e.g. Greek, German, Spanish)
katopsis scan . --lang el

# Custom token budget (default: 10000)
katopsis scan /path/to/repo --budget 6000

# Export structured JSON to stdout
katopsis scan . --format json --stdout

# Verify AI_CODEBASE_MAP.md is up to date (exits 1 on drift, ideal for CI/pre-commit)
katopsis check .
katopsis check . --fast   # Instant stale check via Git HEAD SHA & status

# Install / manage the Git pre-commit hook (auto-updates map before every commit)
katopsis hook install .
katopsis hook install . --binary /path/to/katopsis.exe --lang el
katopsis hook status .
katopsis hook uninstall .

# Opt-in check for newer releases on GitHub (never runs during scan/check)
katopsis update
katopsis update --apply
```

---

## Keep `AI_CODEBASE_MAP.md` Always Up to Date (Zero Manual Chores)

You never have to remember to open the UI or re-scan manually. Because scans are fast and deterministic, keeping the map permanently fresh takes one line with zero background daemon or MCP server:

- **AI Agent Playbook** (automatically added by `katopsis init .` or **Copy Agent Rules** in the UI to `AGENTS.md`, `CLAUDE.md`, or `.cursorrules`):
  ```markdown
  ## Codebase Map (Katopsis)

  - Read `AI_CODEBASE_MAP.md` first. It is deterministically generated from disk: answer architecture, entry-point, route, symbol, and dependency questions directly from it, and open source files only when line-level implementation details are needed.
  - For deep work on a specific feature, symbol, or module (especially on large repos), fetch an on-demand focused slice instead of scanning dozens of files: `katopsis scan . --focus <term> --hops 2 --stdout`.
  - For recent changes or PR reviews, run `katopsis diff . --stdout` (and `katopsis check .` to verify map freshness).
  - After structural changes or before committing, refresh the map with `katopsis scan .`.
  ```
- **Built-in Git `pre-commit` hook (1 command):**
  ```bash
  katopsis hook install .
  ```
  Automatically detects standalone binaries (e.g., `katopsis.exe`), uses LF line endings, preserves any existing `pre-commit` hook, skips cleanly if the binary moves, and stages `AI_CODEBASE_MAP.md` only when it is not ignored by `.gitignore`. You can pass `--binary /path/to/katopsis.exe`, `--lang el`, `--budget 6000`, or `--ignore ...`, check with `katopsis hook status .`, and remove cleanly with `katopsis hook uninstall .`.
- **`pre-commit` framework** (`.pre-commit-config.yaml`):
  ```yaml
  repos:
    - repo: https://github.com/PerseusArkouda/katopsis
      rev: v0.7.3
      hooks:
        - id: katopsis-scan   # or katopsis-check
  ```
- **CI Drift Check:** Add `katopsis check .` to your workflow so pull requests fail if the map drifts out of sync.

---

## Custom Languages (Drop-In Translations)

Katopsis ships with **English (`en`)** and **Greek (`el`)** out of the box, and automatically discovers any custom translation JSON file you add:

1. Open the **Guide & Help** tab in the UI and click **Download `en.json` Template**.
2. Ask your AI assistant to translate the values (keeping the JSON keys intact and updating `_meta.code`, `_meta.name`, and `_meta.ai_language_name`).
3. Paste the translated JSON directly into the built-in **Language Editor** and click **Save & Apply** (or drop the file, e.g. `de.json`, `es.json`, `fr.json`, into `katopsis_data/locales/` or `locales/` next to `katopsis.exe`).
4. Your language appears immediately in the top-right selector, with automatic English fallback for any missing keys.

---

## What Goes Into `AI_CODEBASE_MAP.md`?

| Section | Contents |
| :--- | :--- |
| **1. Snapshot & Ground Rules** | Git branch/HEAD/dirty status, file & LOC scale, active detail tier, compact `Agent Usage` directive, optional AI response language directive, filtered/omitted lockfiles, and pointers to human instruction files (`AGENTS.md`, `CLAUDE.md`, `.cursorrules`). |
| **2. Tech Stack & Commands** | Language breakdown, frameworks, monorepo workspaces, manifests, and verified build/test/lint commands. |
| **3. Directory Topology** | Path-compressed, role-annotated directory tree with automatic depth and breadth budgeting. |
| **4. Entry Points, Routes, Schemas & Symbols** | App entry points, HTTP/API routes with file & line numbers, extracted data models/schemas (Pydantic, SQLAlchemy, dataclass, Prisma, SQL, Drizzle, TypeORM, GraphQL, Protobuf), and centrality-ranked exported symbols. |
| **5. Dependency Hubs, Flow & Watchouts** | Production-only internal backbone files (excluding test, proof, docs, generated, and vendored code) with direct file-to-file `imports:` and `used by:` edges, Focus/Entry-Point dependency graphs, module/layer flow, and optional Architecture Watchouts (import cycles, oversized/coupled files, isolated modules). |
| **6. Recent Git Context** | Working tree changes, recent commits, and meaningful churn hotspots (2+ touches). |

---

## Privacy & Offline Guarantee

- **100% Offline Scanning:** `katopsis scan`, `katopsis check`, and UI startup make **zero network calls**: zero telemetry, zero analytics, and zero background daemons. Your source code never leaves your machine during scanning.
- **Strictly Opt-In Network Actions:** Network requests happen only when you explicitly run `katopsis update` / click **Check Updates** (GitHub Releases API over HTTPS), or when you explicitly run a cloud LLM provider inside the optional **A/B Benchmark** tab.
- **Encrypted Local Key Storage (Optional):** If you choose to remember an API key for the optional **A/B Benchmark** tab, Katopsis encrypts it inside your OS user data folder (`bench_secrets.json` via Windows DPAPI or an authenticated POSIX keystore) and never writes keys inside repositories.
- **No Secret Reading:** Skips `.env` and `.env.*` files completely (only extracts variable names, never values, from explicit templates like `.env.example`).
- **Local UI Security:** Binds to `127.0.0.1` by default, with per-session CSRF token protection, strict `Host`/`Origin` validation, and Content Security Policy headers.

Local UI preferences (`state.json`), optional encrypted benchmark keys (`bench_secrets.json`), and drop-in translations (`locales/`) are stored cleanly inside a single OS data folder (`katopsis_data`):
- **Windows:** `%LOCALAPPDATA%\katopsis_data`
- **macOS:** `~/Library/Application Support/katopsis_data`
- **Linux:** `~/.local/share/katopsis_data`

---

## Contributing

Contributions are welcome, especially new language extractors, framework route detectors, UI improvements, locale translations, and anonymized benchmark reports. Read **[CONTRIBUTING.md](CONTRIBUTING.md)** to get started.

---

## License

MIT: see [LICENSE](LICENSE).
