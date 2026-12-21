<div align="center">

<img src="docs/assets/icon.svg" alt="Katopsis icon" width="72" height="72" />

# Katopsis

**Deterministic, zero-dependency codebase context mapper for AI coding agents.**

Generates a compact, ground-truth `AI_CODEBASE_MAP.md` offline in under a second — via CLI or built-in standalone local UI.

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![Zero Dependencies](https://img.shields.io/badge/dependencies-0-brightgreen.svg)](#why-katopsis)
[![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey.svg)](LICENSE)
[![Latest Release](https://img.shields.io/github/v/release/PerseusArkouda/katopsis)](https://github.com/PerseusArkouda/katopsis/releases/latest)

</div>

---

Katopsis scans any repository (**Python, TypeScript/JS, PHP/Laravel, Flutter/Dart, Go, Rust, Java/Kotlin, C#, C/C++, Ruby, SQL, GraphQL, Protobuf**) and builds an architectural blueprint directly from your files on disk — so AI coding agents immediately know where everything lives, how modules connect, and which commands are verified without burning context window reading files one by one.

### Measured Impact (Initial Orientation Checks)

- **26–48% less context** compared to standard directory tree + README orientation (initial static-context checks)
- **14/15** orientation questions answered from the map alone
- **0.14–0.66s** scan times with **byte-identical** reruns

> Want to verify net token/time impact on **your own** codebase (including cold map-generation overhead and negative cases)? Run the open paired A/B harness in **[`benchmarks/README.md`](benchmarks/README.md)** (`--anonymize` supported for private/enterprise repos).

---

## Visual Local UI

Run `katopsis ui` (or double-click the standalone binary) to launch a clean standalone app window — inspect your project, adjust token budgets, switch UI & AI response language, manage recent projects, copy a ready-to-paste AI prompt, or explore dependency hubs visually — 100% offline.

![Katopsis Local UI — Codebase Map & Project Snapshot](docs/assets/ui-map.png)

<details>
<summary><strong>View Architecture &amp; Dependency Hubs Tab</strong></summary>
<br />

![Katopsis Local UI — Dependency Hubs & Layer Flow](docs/assets/ui-hubs.png)

</details>

---

## Why Katopsis?

- **100% Deterministic & Grounded:** Built via AST and static analysis directly from disk — zero LLM calls, zero hallucinations, byte-identical output for clean diffs.
- **Zero Required Dependencies:** Pure Python 3.10+ standard library core. Fast enough for pre-commit hooks, CI drift checks, and 2,000+ file monorepos.
- **Adaptive Token Budget:** Automatically scales detail (`full`, `balanced`, `hierarchical`) and collapses repeated versioned sibling files (e.g., `pane-v7..v20`) so critical modules stay visible even under tight budgets.
- **Stack-, Route- & Graph-Aware:** Detects languages, frameworks, monorepo workspaces, verified scripts/commands, HTTP routes (FastAPI, Flask, Django, Express, Next.js App Router, Laravel, Spring, Gin, Axum, ASP.NET), and production-only dependency hubs (`tsconfig.json` aliases, PHP PSR-4, Dart `package:` imports, Python/JS/Rust/Go imports).
- **Multi-Language UI & AI Response Directive:** Built-in English and Greek UI plus drop-in JSON translation auto-discovery. Selecting a non-English language (or passing `--lang`) automatically embeds an `AI Response Language` directive in `AI_CODEBASE_MAP.md` so AI assistants reply in your language while keeping code identifiers verbatim.
- **Respects Your Rules:** Never modifies or replaces `AGENTS.md`, `CLAUDE.md`, or `.cursorrules`. Links to them at the top of the map as authoritative instructions.
- **Cross-Platform CLI + Standalone UI:** Works identically on Windows, macOS, and Linux, launching in a clean Chromium `--app` window (zero extra dependencies, automatic browser fallback) or via optional `--desktop` pywebview mode.

---

## Quick Start

### Option 1: Download Prebuilt Binaries (No Python Required)

Grab the latest archive for your OS from the **[GitHub Releases](https://github.com/PerseusArkouda/katopsis/releases/latest)** page:

- **Windows:** unzip `katopsis-windows-x64.zip` and double-click `katopsis.exe` to open the standalone UI (or run `katopsis.exe scan .` in PowerShell).
- **macOS:** extract `katopsis-macos-arm64.tar.gz`, clear the Gatekeeper quarantine flag once (`xattr -d com.apple.quarantine ./katopsis`), and run `./katopsis ui` (or double-click `katopsis`).
- **Linux:** extract `katopsis-linux-x64.tar.gz` and run `./katopsis ui` from a terminal.

### Option 2: Install from Source (Python 3.10+)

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
katopsis ui --browser    # Launch in a regular browser tab
katopsis ui --desktop    # Launch in a pywebview desktop window (requires .[desktop])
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

# Verify AI_CODEBASE_MAP.md is up to date (exits 1 on drift — ideal for CI/pre-commit)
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

You never have to remember to open the UI or re-scan manually. Because scans take `<1s` and are deterministic, keeping the map permanently fresh takes one line — with zero background daemon or MCP server:

- **AI Agent Rule** (add to `AGENTS.md`, `CLAUDE.md`, or `.cursorrules`):
  ```markdown
  Read `AI_CODEBASE_MAP.md` before exploring the repo. After structural changes (or before committing), run `katopsis scan .` to keep the map up to date.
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
      rev: v0.7.0
      hooks:
        - id: katopsis-scan   # or katopsis-check
  ```
- **CI Drift Check:** Add `katopsis check .` to your workflow so pull requests fail if the map drifts out of sync.

---

## Custom Languages (Drop-In Translations)

Katopsis ships with **English (`en`)** and **Greek (`el`)** out of the box, and automatically discovers any custom translation JSON file you add:

1. Open the **Guide & Help** tab in the UI and click **Download `en.json` Template**.
2. Ask your AI assistant to translate the values (keeping the JSON keys intact and updating `_meta.code`, `_meta.name`, and `_meta.ai_language_name`).
3. Drop the file (e.g., `de.json`, `es.json`, `fr.json`) into `katopsis_data/locales/` (see the **Guide & Help** tab or OS paths in [Privacy & Offline Guarantee](#privacy--offline-guarantee) below), or `locales/` next to `katopsis.exe` for portable use.
4. Refresh the UI — your language appears automatically in the top-right selector, with automatic English fallback for any missing keys.

---

## What Goes Into `AI_CODEBASE_MAP.md`?

| Section | Contents |
| :--- | :--- |
| **1. Snapshot & Ground Rules** | Git branch/HEAD/dirty status, file & LOC scale, active detail tier, optional AI response language directive, filtered/omitted lockfiles, and pointers to human instruction files (`AGENTS.md`, `CLAUDE.md`, `.cursorrules`). |
| **2. Tech Stack & Commands** | Language breakdown, frameworks, monorepo workspaces, manifests, and verified build/test/lint commands. |
| **3. Directory Topology** | Path-compressed, role-annotated directory tree with automatic depth and breadth budgeting. |
| **4. Entry Points, Routes, Schemas & Symbols** | App entry points, HTTP/API routes with file & line numbers, extracted data models/schemas (Pydantic, SQLAlchemy, dataclass, Prisma, SQL, Drizzle, TypeORM, GraphQL, Protobuf), and centrality-ranked exported symbols. |
| **5. Dependency Hubs, Flow & Watchouts** | Production-only internal backbone files (excluding test, proof, generated, and vendored code), module/layer dependency flow, and optional Architecture Watchouts (import cycles, oversized/coupled files, isolated modules). |
| **6. Recent Git Context** | Working tree changes, recent commits, and meaningful churn hotspots (2+ touches). |

---

## Privacy & Offline Guarantee

- **100% Offline Scanning:** `katopsis scan`, `katopsis check`, and UI startup make **zero network calls** — zero telemetry, zero analytics, and zero background daemons. Your source code never leaves your machine.
- **Strictly Opt-In Updates:** The only network request is the explicit `katopsis update` command (or clicking **Check Updates** in the UI), which queries the public GitHub Releases API over HTTPS.
- **No Secret Reading:** Skips `.env` and `.env.*` files completely (only extracts variable names, never values, from explicit templates like `.env.example`).
- **Local UI Security:** Binds to `127.0.0.1` by default, with per-session CSRF token protection, strict `Host`/`Origin` validation, and Content Security Policy headers.

Local UI preferences (`state.json`) and drop-in translations (`locales/`) are stored cleanly inside a single OS data folder (`katopsis_data`):
- **Windows:** `%LOCALAPPDATA%\katopsis_data`
- **macOS:** `~/Library/Application Support/katopsis_data`
- **Linux:** `~/.local/share/katopsis_data`

---

## Contributing

Contributions are welcome — especially new language extractors, framework route detectors, UI improvements, and locale translations. Read **[CONTRIBUTING.md](CONTRIBUTING.md)** to get started.

---

## License

MIT — see [LICENSE](LICENSE).
