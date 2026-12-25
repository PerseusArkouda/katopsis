<div align="center">

<img src="https://raw.githubusercontent.com/PerseusArkouda/katopsis/main/docs/assets/icon.svg" alt="Katopsis icon" width="72" height="72" />

# Katopsis

**Deterministic, zero-dependency codebase context mapper for AI coding agents.**

Generates a compact, ground-truth `AI_CODEBASE_MAP.md` offline via CLI or standalone local UI.

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![Zero Dependencies](https://img.shields.io/badge/dependencies-0-brightgreen.svg)](#why-katopsis)
[![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey.svg)](LICENSE)
[![Latest Release](https://img.shields.io/github/v/release/PerseusArkouda/katopsis)](https://github.com/PerseusArkouda/katopsis/releases/latest)
[![PyPI](https://img.shields.io/pypi/v/katopsis.svg?color=blue)](https://pypi.org/project/katopsis/)

</div>

---

Scans Python, TS/JS, PHP, Dart, Go, Rust, Java/Kotlin, C#, C/C++, Ruby, SQL, GraphQL, and Protobuf repos directly from disk so AI agents know architecture, routes, schemas, and dependencies upfront without burning context reading files one by one.

### Paired A/B Benchmark Results

Cold scans (cache off), isolated Arm A, and 100% of map prep time and map tokens billed to Arm B across 4 read-only comprehension tasks (onboarding, blast radius, end-to-end trace, symbol localization).

| Repo | Runner | Tokens | Time | Tools | Score | Verdict |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **263K&nbsp;LOC** | `agy-cli`·Focus\* | 🟢&nbsp;**−82.8%** | 🟢&nbsp;**−72.1%** | 🟢&nbsp;**−96.5%** | `0.89→1.00` | 🟢&nbsp;**POS** |
| **263K&nbsp;LOC** | `codex-cli`·Focus\* | 🟡&nbsp;**−11.6%** | 🟢&nbsp;**−61.4%** | 🟢&nbsp;**−100%** | `0.73→0.98` | 🟢&nbsp;**POS** |
| **FastAPI** | `gemini-3.1-fl`·Full | 🟡&nbsp;**−46.8%** | 🟢&nbsp;**−51.7%** | 🟢&nbsp;**−82.1%** | `0.45→0.91` | 🟢&nbsp;**POS** |
| **FastAPI** | `gemini-3.1-fl`·Focus | 🟢&nbsp;**−62.8%** | 🟢&nbsp;**−68.9%** | 🟢&nbsp;**−100%** | `0.45→0.91` | 🟢&nbsp;**POS** |
| **FastAPI** | `qwen3.5-9b`·Focus\* | 🔴&nbsp;**+22.6%** | 🔴&nbsp;**+89.3%** | 🟠&nbsp;**+2.9%** | `0.25→0.45` | 🟡&nbsp;**MIXED** |
| **Katopsis** | `codex-cli`·Full | 🟠&nbsp;**−0.3%** | 🟡&nbsp;**−45.9%** | 🟢&nbsp;**−85.7%** | `0.73→0.84` | 🟢&nbsp;**POS** |
| **Katopsis** | `qwen3.5-9b`·Full | 🟢&nbsp;**−59.7%** | 🟠&nbsp;**−6.2%** | 🟢&nbsp;**−81.2%** | `0.21→0.83` | 🟢&nbsp;**POS** |
| **Katopsis** | `qwen3.5-9b`·Focus | 🟢&nbsp;**−62.4%** | 🟡&nbsp;**−12.4%** | 🟢&nbsp;**−82.5%** | `0.21→0.77` | 🟢&nbsp;**POS** |

<sub>**Scale:** 🟢 ≤−50% · 🟡 −10%..−49% · 🟠 ±9% · 🔴 ≥+10% | **Verdict:** 🟢 **POS** (`NET POSITIVE`) · 🟡 **MIXED** (trade-off / quality rescue) · 🔴 **NEG** (`NET NEGATIVE`)</sub>  
<sub>**Local:** `qwen/qwen3.5-9b` (`Q4_K_M`, 32K ctx) on Ryzen 5700X, 32GB RAM, Radeon 7700XT 12GB, LM Studio (Vulkan). `1 run/task` indicative.</sub>

<details>
<summary><strong>Notes, total tokens, pass rates &amp; SHA-256 hashes</strong></summary>

- **2,418 files / 263K LOC (`agy-cli`, Focus\*, 3 runs/task):** Total tokens **-87.8%**, pass rate `75.0% -> 100.0%`, SHA-256 `2675710d822d`.
- **2,418 files / 263K LOC (`codex-cli`, Focus\*, 3 runs/task):** Total tokens **-74.7%**, pass rate `41.7% -> 100.0%`, SHA-256 `a75f509b901d`.
- **FastAPI (`gemini-3.1-flash-lite`, Full, 1 run/task):** Total tokens `+39.0%` (uncached `-46.8%`), SHA-256 `1699adf7a00b`.
- **FastAPI (`gemini-3.1-flash-lite`, Focus, 1 run/task):** Total tokens **-60.4%**, SHA-256 `23c5e832045e`.
- **FastAPI (`qwen3.5-9b` local, Focus\*, 32K ctx, 1 run/task):** Shown as **MIXED** in the table above due to the cost trade-off (harness verdict: `NET POSITIVE` via quality rescue: score `0.25 -> 0.45`, pass rate `25.0% -> 50.0%`, efficiency **+47.6%**), SHA-256 `2bf01a46b1bf`. Two tasks won cleanly (`onboarding_fastapi_core`: `-91.0%` tokens, 0 tools, `0.80`; `localize_depends_marker`: `-37.8%` tokens, `0.00 -> 1.00`), while the other two hit 15-turn loops (26-34 tool calls) reading large files.
- **Katopsis (`codex-cli`, Full, 1 run/task):** Total tokens **-46.1%**, pass rate `50.0% -> 75.0%`, SHA-256 `682170e6c140`.
- **Katopsis (`qwen3.5-9b` local, Full, 32K ctx, 1 run/task):** Total tokens **-59.7%** (median `136,496 -> 15,629`), pass rate `25.0% -> 50.0%`, efficiency **+906%**, SHA-256 `305c633b8207`.
- **Katopsis (`qwen3.5-9b` local, Focus, 32K ctx, 1 run/task):** Total tokens **-62.4%** (median `109,385 -> 12,508`), pass rate `25.0% -> 50.0%`, 4/4 tasks `NET POSITIVE`, efficiency **+894%**, SHA-256 `c136e4f0d2fb`.

*\*Onboarding tasks had no focus query and ran Full Map.*  
*Note: `8192` context is too small for full-map or multi-tool runs on large repos; `32K` is a practical baseline, though smaller local models can still fill it during long blind file-reading loops (e.g., 7K-LOC files).*

</details>

> Outcomes depend on model, harness, and context window. Measure your own repo via the UI **A/B Benchmark** tab or **[`benchmarks/README.md`](benchmarks/README.md)** (`--anonymize` supported).

---

## Visual Local UI

Run `katopsis ui` to inspect maps, tune token budgets, switch languages, copy agent rules, browse dependency hubs, or run paired A/B benchmarks. Core scanning is 100% offline.

![Katopsis Local UI: Codebase Map & Project Snapshot](https://raw.githubusercontent.com/PerseusArkouda/katopsis/main/docs/assets/ui-map.png)

<details>
<summary><strong>Dependency Hubs Tab</strong></summary>
<br />

![Katopsis Local UI: Dependency Hubs & Layer Flow](https://raw.githubusercontent.com/PerseusArkouda/katopsis/main/docs/assets/ui-hubs.png)

</details>

---

## Why Katopsis?

- **Deterministic & Grounded:** AST + static analysis directly from disk; zero LLM calls, byte-identical output.
- **Zero Dependencies:** Pure Python 3.10+ stdlib core; fast enough for pre-commit hooks and 2,000+ file repos.
- **Adaptive Token Budget:** Scales detail (`full`, `balanced`, `hierarchical`), filters auxiliary docs/examples/tests, and collapses versioned siblings so core code stays visible.
- **Stack, Route & Graph Aware:** Detects frameworks, workspaces, commands, HTTP routes, data models/schemas, and dependency hubs with direct `imports:` / `used by:` edges.
- **Focus Slicing & Agent Playbook:** `--focus` ranks exact source matches ahead of docs; `katopsis init` adds concise agent rules for on-demand `--focus`, `diff`, `check`, and `scan`.
- **Built-In A/B Benchmarks & i18n:** Optional CLI/UI harness with `--stale-ref`, optional `$/1M` pricing (`cost` / tokens per passed task), runner metadata (`resolved_model`, `--effort`, `cli_version`), and `--anonymize`, plus English/Greek/French UI and drop-in JSON translations (`--lang`).
- **Respects Existing Rules:** Never modifies `AGENTS.md`, `CLAUDE.md`, or `.cursorrules`; indexes root and nested rule files (`AGENTS.override.md`, `.github/copilot-instructions.md`) and warns when a Codex root-to-dir chain exceeds 32 KiB.

---

## Quick Start

```bash
# Run instantly with uv (zero install)
uvx katopsis scan .
uvx katopsis ui

# Or install via pipx / pip
pipx install katopsis
pip install katopsis
```

- **Prebuilt Binaries (no Python):** Grab Windows/macOS/Linux archives from **[GitHub Releases](https://github.com/PerseusArkouda/katopsis/releases/latest)**. *(macOS: run `xattr -d com.apple.quarantine ./katopsis` once.)*
- **From Source:** `git clone https://github.com/PerseusArkouda/katopsis.git && cd katopsis && pip install -e .` *(optional native window: `.[desktop]`)*

---

## Usage

```bash
katopsis ui                     # Standalone app window (falls back to browser)
katopsis ui --browser           # Regular browser tab
katopsis ui --network-access    # Serve on LAN / Tailscale (0.0.0.0, headless)

katopsis init .                 # Generate map, install pre-commit hook, add agent rule
katopsis scan .                 # Generate AI_CODEBASE_MAP.md
katopsis scan . --focus auth --hops 1   # Default 4,500-token cap (override with --budget)
katopsis scan . --format json            # Prints JSON to stdout unless -o/--output is given
katopsis scan . --workspaces    # Monorepo root index + per-workspace maps
katopsis scan . --budget 6000 --lang el
katopsis diff . --base main     # Changed files + upstream blast radius
katopsis check . --fast         # Exit 1 on drift (CI / pre-commit)

katopsis hook install .         # Auto-update map before every commit (status / uninstall)
katopsis hook install . --refresh-on-move  # Also refresh on branch checkout / merge (skips tracked maps)
katopsis hook uninstall . --move-only      # Remove only post-checkout / post-merge hooks
katopsis update                 # Opt-in release check (--apply to upgrade)
```

See the **[User Guide](docs/USER_GUIDE.md)** for a full walkthrough, or run `katopsis help <command>`. Focus slices default to `4,500` tokens with exact-first symbol/file/route matching and route prioritization (override with `--budget`), and `--format json` prints to `stdout` unless `--output` is passed. Custom `--output` paths inside the repo are excluded automatically from discovery, git dirty checks, and `check`.

### Keep It Fresh Automatically

- **Agent Routing Hint** (`katopsis init .` or UI **Copy Agent Rules**): adds a compact, portable (`katopsis`) routing hint telling agents to read `AI_CODEBASE_MAP.md` once when orienting, skip it for known-file edits (and not reload it per turn or in subagents), use `katopsis scan . --focus <term> --hops 2 --stdout` (or `katopsis scan . --workspaces` for monorepos), `diff`, `check`, and `scan` (if no git hook).
- **Git Hook:** `katopsis hook install .` (supports `--binary`, `--lang`, `--budget`, `--ignore`, LF line endings, preserves existing hooks, and supports `KATOPSIS_SKIP_HOOK=1`). Add `--refresh-on-move` (or enable the UI checkbox) to also install opt-in `post-checkout` (branch switches only, `$3 == 1`) and `post-merge` hooks, which auto-skip whenever `AI_CODEBASE_MAP.md` is tracked in Git so checkouts and merges never dirty your working tree. Remove only those move hooks with `katopsis hook uninstall . --move-only`. It refreshes the map only on Git events; avoid adding prompt or subagent hooks that reload the map on every turn.
- **`pre-commit` framework:**
  ```yaml
  repos:
    - repo: https://github.com/PerseusArkouda/katopsis
      rev: v0.8.3
      hooks:
        - id: katopsis-scan   # or katopsis-check
  ```
- **CI:** Add `katopsis check .` to catch map drift on PRs.

### Drop-In Translations

Built-in: **English (`en`)**, **Greek (`el`)**, and **French (`fr`)**. Open **Guide & Help** in the UI to download `en.json`, translate values (updating `_meta.code`, `_meta.name`, `_meta.ai_language_name`), and paste into the **Language Editor** (**Save & Apply**). Selecting a non-English language adds an `AI Response Language` directive to `AI_CODEBASE_MAP.md`.

---

## Map Sections

| Section | Contents |
| :--- | :--- |
| **1. Snapshot & Ground Rules** | Git status/SHA (`branch <name> - dirty (N uncommitted changes; base <sha>)` when dirty; JSON adds `dirty`, `base_commit`, `exact_commit_match`, `uncommitted_count`), LOC scale, detail tier, `Agent Usage` line, optional language directive, links to human rules. |
| **2. Tech Stack & Commands** | Languages, frameworks, workspaces, manifests, auto-detected commands (lockfile-aware JS/TS + Laravel/Pest/PHPUnit). |
| **3. Directory Topology** | Path-compressed, role-annotated tree under token budget (safe Laravel/JS clutter ignores). |
| **4. Entry Points, Routes & Schemas** | Entry points, HTTP routes (`file:line`, `(showing N of M)` + per-file omitted breakdown when truncated), data models/schemas, ranked exported symbols. |
| **5. Dependency Hubs & Watchouts** | Production-only hubs with `imports:` / `used by:` edges, layer flow, cycles, oversized/orphan files. |
| **6. Recent Git Context** | Dirty files, recent commits, churn hotspots (2+ touches). |

---

## Privacy & Local Storage

- **100% Offline Scanning:** Zero network calls, telemetry, or daemons during `scan`, `check`, or UI startup.
- **Opt-In Network Only:** Network is used only for `katopsis update` or cloud LLM benchmark runs.
- **Safe by Default:** Skips `.env` / `.env.*`, encrypts optional benchmark API keys (`bench_secrets.json`), and binds UI to `127.0.0.1` with CSRF, `Host`/`Origin`, and CSP checks.

Local UI data (`katopsis_data`): `%LOCALAPPDATA%\katopsis_data` (Windows) · `~/Library/Application Support/katopsis_data` (macOS) · `~/.local/share/katopsis_data` (Linux).

---

## Contributing & License

Contributions welcome (extractors, route detectors, UI, locales, anonymized benchmarks): see **[CONTRIBUTING.md](CONTRIBUTING.md)**. MIT License: see [LICENSE](LICENSE).
