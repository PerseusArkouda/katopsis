# Changelog

All notable changes to Katopsis are documented in this file.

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
