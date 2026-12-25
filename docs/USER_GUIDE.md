# Katopsis User Guide

Welcome! This guide explains how to use **Katopsis** in plain English, with no deep command-line experience required.

## What Does Katopsis Do?

When you ask an AI assistant (like ChatGPT, Claude, Gemini, Cursor, or Antigravity) to help with a software project, the AI often wastes time guessing where files are or how things connect.

Katopsis scans your project folder and generates a single clean summary file called **`AI_CODEBASE_MAP.md`**. Think of it as an **architectural floor plan** of your project that any AI can read in seconds.

- **100% Private:** Everything happens locally on your computer. Your files are never uploaded anywhere.
- **100% Accurate:** Katopsis reads your real files directly; it never invents or guesses details.

---

## Step-by-Step with the Visual UI

### 1. Open Katopsis
- **Windows prebuilt binary:** Double-click `katopsis.exe`.
- **macOS prebuilt binary:** Extract the archive, run `xattr -d com.apple.quarantine ./katopsis` once in Terminal, then double-click `katopsis` or run `./katopsis ui`.
- **From terminal (Windows/macOS/Linux):**

```bash
katopsis ui            # Opens in a clean standalone app window
katopsis ui --browser         # Opens in a regular browser tab instead
katopsis ui --network-access  # Serve on your local network / Tailscale (headless)
```

Use `--network-access` only on a trusted LAN, VPN, or Tailscale network. On remote clients, type or paste the server folder path instead of clicking **Browse**.

Katopsis launches automatically in its own standalone window (or falls back to your default web browser if no Chromium-based browser is installed).

### 2. Pick Your Project Folder
- Click **Browse** and select your project folder (or paste the folder path).
- Katopsis remembers your **Recent Projects** so you can switch between them with one click. Click **`×`** on any chip to remove a single project, or **Clear** to reset the list.

### 3. Choose a Detail Level
Pick one of the three presets:
- **Compact (4,000 tokens):** Best for quick questions or pasting into a short chat.
- **Balanced (10,000 tokens):** Recommended default for most projects and AI coding tools.
- **Detailed (20,000 tokens):** Best when planning big changes with models that have large context windows.

Click **Scan Project**.

### 4. Use the Generated Map with Your AI
You have three quick actions in the top-right bar:

- **Using an AI coding editor (Cursor, Antigravity, Windsurf, Claude Code, Copilot):**
  Click **Save AI_CODEBASE_MAP.md**. This saves the map directly inside your project folder. Start your AI session by saying:
  > *"If you need broad architecture or dependency orientation, read `AI_CODEBASE_MAP.md` once first."*

- **Using a web AI chat (ChatGPT, Claude, Gemini):**
  Click **Copy AI Prompt**. Paste it directly into a new chat, then type your question or task underneath.

- **Want agents to know how to use Katopsis automatically?**
  In the **Automation & Setup** section of the sidebar, click **1-Click Auto-Setup** to save the map, enable the Git hook, and add a portable (`katopsis`) routing hint to `AGENTS.md` / `CLAUDE.md`, or click **Copy Agent Rules** to copy it (when running a standalone binary off `PATH`, an optional toggle lets you embed the local CLI path for personal global rules only).

- **Need just the raw map?** Click **Copy Markdown**.

---

## Language & AI Response Directive

Use the **Language selector** in the top-right utility area to switch the interface language (ships with **English**, **Ελληνικά**, and **Français** built in).

When you select a non-English language (or run `katopsis scan . --lang el` from the CLI), Katopsis automatically adds an **AI Response Language** directive to Section 1 of `AI_CODEBASE_MAP.md`, so AI assistants reply in your language while keeping code identifiers, file paths, and commands verbatim.

### Adding Your Own Language (Drop-In Translations)
1. Open the **Guide & Help** tab and click **Download `en.json` Template**.
2. Ask your AI assistant to translate the text values (keep the JSON keys unchanged and update `_meta.code`, `_meta.name`, and `_meta.ai_language_name`).
3. Paste the translated JSON into the in-app **Language Editor** and click **Save & Apply** (or drop the file, e.g. `de.json`, `es.json`, `ja.json`, into `katopsis_data/locales/` or `locales/` next to `katopsis.exe`).
4. Your language appears immediately in the selector, with English fallback for any missing keys.

---

## Understanding the Tabs

- **`AI_CODEBASE_MAP.md`:** The exact blueprint file that your AI will read.
- **`Hubs & Flow`:**
  - **Core Dependency Hubs** lists the most important backbone files that many other files rely on.
  - **Interactive Dependency Graph & Blast Radius:** Click any node (or hub row) to highlight everything that depends on it (upstream blast radius) and everything it depends on (downstream dependencies), or click **Focus Map** to slice the map around that file.
  - **Module / Layer Flow** shows how major folders connect to each other.
  - **Architecture Health & Watchouts** flags import cycles, oversized/high-coupling files, and isolated modules.
- **`Symbols & Routes`:** A searchable directory of every API endpoint (like `POST /api/login`) and public function/class in your project.
- **`A/B Benchmark`:** Optional measurement tool (core scanning never needs an API key) to compare a Naked Agent against a Katopsis-equipped Agent on your project with live progress, paired charts, encrypted optional key storage, and self-contained AI-ready Markdown/JSON reports (`Anonymize for sharing` strips repo names, paths, prompts, and answers while keeping verifiable metrics and a SHA-256 hash).
- **`Raw JSON`:** Structured data for developers and automation scripts.
- **`Guide & Help`:** Built-in offline reference, CLI cheatsheet, and drop-in Language Editor right inside the app.

---

## Command Line Quick Reference

Run `katopsis help` (or `katopsis help <command>`, e.g., `katopsis help scan`) at any time to see all available commands and examples. `--focus` defaults to a `4,500`-token cap with exact-first matching so route-path substrings do not hide matching controllers/services (pass `--budget` to expand), and `--format json` prints to `stdout` unless `--output` is given.

```bash
katopsis init .                 # 1-step setup: map + Git hook + agent rule
katopsis scan .                # Generate AI_CODEBASE_MAP.md
katopsis scan . --focus auth   # Slice map to one subsystem (default 4,500-token cap; override with --budget)
katopsis scan . --format json  # Print JSON to stdout unless -o/--output is specified
katopsis diff . --base main    # PR/diff map with upstream blast radius
katopsis scan . --workspaces   # Root index + per-workspace micro-maps
katopsis scan . --lang el      # Include AI response language directive
katopsis check .               # Verify map is up to date (CI / pre-commit)
katopsis check . --fast        # Instant stale check via Git HEAD & status
katopsis hook install .        # Auto-update map before every commit
katopsis hook install . --refresh-on-move  # Also refresh on branch checkout / merge
katopsis hook uninstall . --move-only      # Remove only post-checkout / post-merge hooks
katopsis hook uninstall .      # Remove Katopsis blocks from Git hooks
katopsis update                # Opt-in check for newer releases on GitHub
```

When a working tree has uncommitted changes, Section 1 marks it unambiguously as `branch <name> - dirty (N uncommitted changes; base <sha>)` (never `@ <sha>`), and `--format json` includes backwards-compatible `git` fields: `dirty`, `base_commit`, `exact_commit_match`, and `uncommitted_count`. Custom `--output <path>` files inside the repo are excluded from discovery, Git status/churn, and `check` automatically (including collapsed untracked directories). Safe framework clutter ignores skip Laravel runtime caches (`bootstrap/cache/`, `storage/framework/`, `storage/logs/`, `storage/debugbar/`, root `storage/` when `artisan` exists, `_ide_helper*.php`, `.phpstorm.meta.php`) and generated JS/TS artifacts (`next-env.d.ts`, `auto-imports.d.ts`, `components.d.ts`, `.vite/`, `.parcel-cache/`, `storybook-static/`, `.astro/`, `*.min.mjs`, `*.min.cjs`, `*.chunk.js`) without hiding `src/storage/` or hand-written `*.d.ts`. Truncated route lists show `(showing N of M)` with a per-file omitted breakdown and `--focus <term>` / `--budget` hint, and Section 2 auto-detects JS/TS package manager prefixes (`pnpm`, `yarn`, `bun`, `npm`) while skipping npm's `"Error: no test specified"` placeholder as well as Laravel/Pest/PHPUnit test commands.

---

## Keep `AI_CODEBASE_MAP.md` Always Up to Date (Zero Manual Chores)

You never have to remember to open the UI or re-scan manually. Because scans are fast and deterministic, keeping the map permanently fresh takes one line with zero background daemon or MCP server:

- **AI Agent Routing Hint** (added by **1-Click Auto-Setup**, `katopsis init .`, or **Copy Agent Rules** in the UI to `AGENTS.md`, `CLAUDE.md`, or `.cursorrules`; always uses portable `katopsis` in project files):
  ```markdown
  ## Codebase Map (Katopsis)

  - `AI_CODEBASE_MAP.md` is an optional deterministic routing index. Read it once for broad architecture, entry-point, route, or dependency orientation before wide searches; skip it when target files are known or for small edits, and do not reload it each turn or in subagents.
  - Targeted module slice (large repos): `katopsis scan . --focus <term> --hops 2 --stdout` (or `katopsis scan . --workspaces` for monorepos).
  - Changes / drift: `katopsis diff . --stdout` | `katopsis check .`.
  - Refresh before committing (if no git hook): `katopsis scan .`.
  ```
- **Built-in Git hooks (`pre-commit` + optional checkout/merge):**
  ```bash
  katopsis hook install .
  # Optional: also refresh on branch checkout ($3 == 1) and merge
  katopsis hook install . --refresh-on-move
  ```
  Works with both `pip install` and standalone `katopsis.exe` (use `--binary /path/to/katopsis.exe` to pin a specific binary path). It keeps existing hooks intact, uses LF line endings, supports `KATOPSIS_SKIP_HOOK=1` to bypass hook execution anytime, and only stages `AI_CODEBASE_MAP.md` on commit when not in `.gitignore`. When `--refresh-on-move` (or the UI checkbox "Also refresh on checkout / merge") is enabled, `post-checkout` skips file checkouts (`git checkout -- <file>`) and both move hooks automatically skip whenever `AI_CODEBASE_MAP.md` is tracked in Git so checkouts and merges never dirty your working tree. Remove only the move hooks with `katopsis hook uninstall . --move-only`, or remove all Katopsis blocks with `katopsis hook uninstall .`. Avoid adding prompt or subagent hooks that reload `AI_CODEBASE_MAP.md` on every turn.
- **`pre-commit` framework** (`.pre-commit-config.yaml`):
  ```yaml
  repos:
    - repo: https://github.com/PerseusArkouda/katopsis
      rev: v0.8.3
      hooks:
        - id: katopsis-scan   # or katopsis-check
  ```
- **CI Drift Check:** Add `katopsis check .` to your workflow so pull requests fail if the map drifts out of sync.

---

## Privacy & Offline Guarantee

Katopsis scans **100% locally** with zero telemetry, zero analytics, and zero background daemons. Your source code never leaves your machine during scanning. Network calls happen only when you explicitly click **Check Updates** (`katopsis update`) or run a cloud LLM provider inside the optional **A/B Benchmark** tab.

Local UI preferences (`state.json`), optional encrypted benchmark keys (`bench_secrets.json`, encrypted with OS DPAPI on Windows or an authenticated keystore on POSIX), and drop-in translations (`locales/`) are stored cleanly inside a single OS data folder (`katopsis_data`):
- **Windows:** `%LOCALAPPDATA%\katopsis_data`
- **macOS:** `~/Library/Application Support/katopsis_data`
- **Linux:** `~/.local/share/katopsis_data`

---

## Frequently Asked Questions

**Will Katopsis overwrite my `AGENTS.md`, `CLAUDE.md`, or `.cursorrules`?**
No. Katopsis only writes `AI_CODEBASE_MAP.md` and links to your human instruction files at the top so AI agents read them first.

**Does Katopsis read my `.env` passwords or API keys?**
No. Katopsis ignores `.env` files and only extracts variable names (never values) from template files like `.env.example`.

**Does Katopsis connect to the internet?**
Never during scans or startup. Network requests happen only when you explicitly click **Check Updates** (`katopsis update`) or run a cloud provider in the optional **A/B Benchmark** tab.

**When should I re-run Katopsis?**
You can automate it completely (via a 1-line rule in `AGENTS.md`/`CLAUDE.md` or a Git `pre-commit` hook), or re-run manually whenever you add new features, folders, or routes.
