<div align="center">

<img src="docs/assets/icon.svg" alt="Katopsis icon" width="72" height="72" />

# Katopsis

**Deterministic, zero-dependency codebase context mapper for AI coding agents.**

Generates a compact, ground-truth `AI_CODEBASE_MAP.md` offline in under a second — via CLI or built-in local UI.

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![Zero Dependencies](https://img.shields.io/badge/dependencies-0-brightgreen.svg)](#why-katopsis)
[![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey.svg)](LICENSE)
[![Latest Release](https://img.shields.io/github/v/release/PerseusArkouda/katopsis)](https://github.com/PerseusArkouda/katopsis/releases/latest)

</div>

---

Katopsis scans any repository (**Python, TypeScript/JS, PHP/Laravel, Flutter/Dart, Go, Rust, Java/Kotlin, C#, C/C++, Ruby, SQL, GraphQL, Protobuf**) and builds an architectural blueprint directly from your files on disk — so AI coding agents immediately know where everything lives, how modules connect, and which commands are verified without burning context window reading files one by one.

### Measured Impact (Paired Evaluation on Real Repos)

- **26–48% less context** compared to standard directory tree + README orientation
- **14/15** orientation questions answered from the map alone
- **0.14–0.66s** scan times with **byte-identical** reruns

---

## Visual Local UI

Run `katopsis ui` (or double-click the standalone binary) to inspect your project, adjust token budgets, copy a ready-to-paste AI prompt, or explore dependency hubs visually — 100% offline.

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
- **Respects Your Rules:** Never modifies or replaces `AGENTS.md`, `CLAUDE.md`, or `.cursorrules`. Links to them at the top of the map as authoritative instructions.
- **Cross-Platform CLI + UI:** Works identically on Windows, macOS, and Linux, with prebuilt standalone executables and an optional native `--desktop` window.

---

## Quick Start

### Option 1: Download Prebuilt Binaries (No Python Required)

Grab the latest archive for your OS from the **[GitHub Releases](https://github.com/PerseusArkouda/katopsis/releases/latest)** page:

- **Windows:** unzip `katopsis-windows-x64.zip` and double-click `katopsis.exe` to open the UI (or run `katopsis.exe scan .` in PowerShell).
- **macOS:** extract `katopsis-macos-arm64.tar.gz`, clear the Gatekeeper quarantine flag once (`xattr -d com.apple.quarantine ./katopsis`), and run `./katopsis ui` (or double-click `katopsis`).
- **Linux:** extract `katopsis-linux-x64.tar.gz` and run `./katopsis ui` from a terminal.

### Option 2: Install from Source (Python 3.10+)

```bash
git clone https://github.com/PerseusArkouda/katopsis.git
cd katopsis
pip install -e .
```

_(Optional native desktop window: `pip install -e ".[desktop]"`)_

---

## Usage

### Visual UI

```bash
katopsis ui              # Launch local web UI in your browser
katopsis ui --desktop    # Launch in a native desktop window (requires .[desktop])
```

See the **[User Guide](docs/USER_GUIDE.md)** for a jargon-free walkthrough.

### Command Line & CI

```bash
# Generate AI_CODEBASE_MAP.md in the current project
katopsis scan .

# Custom token budget (default: 10000)
katopsis scan /path/to/repo --budget 6000

# Export structured JSON to stdout
katopsis scan . --format json --stdout

# Verify AI_CODEBASE_MAP.md is up to date (exits 1 on drift — ideal for CI/pre-commit)
katopsis check .

# Opt-in check for newer releases on GitHub (never runs during scan/check)
katopsis update
katopsis update --apply
```

---

## What Goes Into `AI_CODEBASE_MAP.md`?

| Section                               | Contents                                                                                                                                                                            |
| :------------------------------------ | :---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **1. Snapshot & Ground Rules**        | Git branch/HEAD/dirty status, file & LOC scale, active detail tier, filtered/omitted lockfiles, and pointers to human instruction files (`AGENTS.md`, `CLAUDE.md`, `.cursorrules`). |
| **2. Tech Stack & Commands**          | Language breakdown, frameworks, monorepo workspaces, manifests, and verified build/test/lint commands.                                                                              |
| **3. Directory Topology**             | Path-compressed, role-annotated directory tree with automatic depth and breadth budgeting.                                                                                          |
| **4. Entry Points, Routes & Symbols** | App entry points, HTTP/API routes with file & line numbers, and centrality-ranked exported symbols (with versioned sibling deduplication).                                          |
| **5. Dependency Hubs & Flow**         | Production-only internal backbone files (excluding test/proof import inflation) and module/layer dependency flow.                                                                   |
| **6. Recent Git Context**             | Working tree changes, recent commits, and meaningful churn hotspots (2+ touches).                                                                                                   |

---

## Privacy & Safety

- **100% Offline Scanning:** `katopsis scan`, `katopsis check`, and UI startup make **zero network calls**.
- **Strictly Opt-In Updates:** The only network call in the codebase is the explicit `katopsis update` command (or clicking **Check Updates** in the UI), which queries the GitHub Releases API over HTTPS.
- **No Secret Reading:** Never reads secret values from `.env` files (only variable names from explicit templates like `.env.example`).
- **Local UI Security:** Binds to `127.0.0.1` only, with per-session CSRF token protection on all API endpoints.

---

## Contributing

Contributions are welcome — especially new language extractors, framework route detectors, and UI improvements. Read **[CONTRIBUTING.md](CONTRIBUTING.md)** to get started.

## License

MIT — see [LICENSE](LICENSE).
