# Katopsis

**Universal, 100% deterministic, adaptive codebase context mapper (`AI_CODEBASE_MAP.md`) for AI coding agents — with zero required dependencies and a built-in cross-platform UI.**

Katopsis scans any repository (Python, TypeScript/JS, PHP/Laravel, Flutter/Dart, Go, Rust, Java/Kotlin, C#, C/C++, Ruby, SQL, GraphQL, Protobuf) and produces a compact, ground-truth architectural map so AI assistants immediately understand where everything lives, how modules connect, and which commands are verified.

---

## Why Katopsis?

- **100% Deterministic & Grounded:** Built directly from real files on disk — zero LLM calls, zero hallucinations, clean diffs.
- **Zero Required Dependencies:** Pure Python 3.10+ standard library core. Runs in milliseconds to a few seconds, even on 2,000+ file monorepos.
- **Adaptive Token Budget:** Automatically scales detail (`full`, `balanced`, `hierarchical`) so the map stays crisp without overflowing your AI's context window.
- **Stack- & Workspace-Aware:** Detects languages, frameworks, monorepo workspaces, verified scripts/commands, API routes (FastAPI, Flask, Django, Express, Next.js App Router, Laravel, Spring, Gin, Axum, ASP.NET), and internal dependency hubs (`tsconfig.json` aliases, PHP PSR-4, Dart `package:` imports, Python/JS/Rust/Go imports).
- **Clean Separation:** Never modifies or replaces human instructions (`AGENTS.md`, `CLAUDE.md`, `.cursorrules`). Instead, it links to them at the top as authoritative rules.
- **Built-in Cross-Platform UI:** Visual offline interface for both technical and non-technical users on Windows, macOS, and Linux (`katopsis ui`, plus optional native `--desktop` mode).

---

## Quick Start

### Download Prebuilt Binaries (No Python Required)

Download the latest release for **Windows**, **macOS**, or **Linux** from the **GitHub Releases** page:

- **Windows:** unzip `katopsis-windows-x64.zip` and double-click `katopsis.exe` to open the UI (or run `katopsis.exe scan .` in PowerShell).
- **macOS:** extract `katopsis-macos-arm64.tar.gz` and run `./katopsis ui`.
- **Linux:** extract `katopsis-linux-x64.tar.gz` and run `./katopsis ui`.

### Or Install from Source (Python 3.10+)

```bash
git clone [https://github.com/](https://github.com/)PerseusArkouda/katopsis.git
cd katopsis
pip install -e .
```

*(Optional native desktop window: `pip install -e ".[desktop]"`)*

### Option A: Visual UI (Recommended for Everyone)

```bash
katopsis ui
```

Or open in a native desktop window (requires `.[desktop]`):

```bash
katopsis ui --desktop
```

See the **[User Guide](docs/USER_GUIDE.md)** for a jargon-free walkthrough.

### Option B: Command Line (Developers & CI)

```bash
# Generate AI_CODEBASE_MAP.md in the current project
katopsis scan .

# Custom token budget (default: 10000)
katopsis scan /path/to/repo --budget 6000

# Export structured JSON to stdout
katopsis scan . --format json --stdout

# Verify AI_CODEBASE_MAP.md is up to date (exits 1 on drift — ideal for CI/pre-commit)
katopsis check .
```

---

## What Goes Into `AI_CODEBASE_MAP.md`?

1. **Snapshot & Ground Rules:** Git branch/HEAD/dirty status, scale, applied detail tier, and pointers to human instruction files (`AGENTS.md`, `CLAUDE.md`, `.cursorrules`, `README.md`).
2. **Tech Stack, Workspaces & Commands:** Language breakdown, detected frameworks, workspaces, manifests, and verified build/test/lint commands.
3. **Directory Topology:** Path-compressed, role-annotated directory tree with automatic breadth/depth budgeting.
4. **Entry Points, Routes & Public Surface:** App entry points, HTTP/API routes with file/line numbers, and top-ranked exported symbols prioritized by architectural centrality.
5. **Dependency Hubs & Architecture Flow:** Most-imported internal backbone files and production layer-to-layer dependency flow.
6. **Recent Git Context:** Working tree changes, recent commits, and churn hotspots.

---

## Privacy & Safety

Katopsis runs **100% locally and offline**. It never sends source code to external servers and never reads secret values from `.env` files (only variable names from explicit templates like `.env.example`).

---

## Contributing

Contributions are welcome — especially new language extractors, framework route detectors, and UI improvements. Read **[CONTRIBUTING.md](CONTRIBUTING.md)** to get started.

## License

MIT — see [LICENSE](LICENSE).
