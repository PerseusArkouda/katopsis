# Katopsis Paired A/B Agent Benchmark Harness

This directory contains an open, reproducible, **zero-dependency** (Python 3.10+ stdlib only) harness to measure whether giving a coding agent a Katopsis `AI_CODEBASE_MAP.md` actually helps or hurts compared to a **naked agent** exploring the repo with read-only tools.

## Why This Exists

Generating extra context files is **not free**. A fair benchmark must bill:

1. **Map generation time (`prep_time_ms`)** — added directly to Arm B's `total_wall_ms` (cold scan by default; pass `--use-cache` to measure cached scans).
2. **Map prompt tokens (`map_tokens`)** — the entire rendered map is injected into Arm B's prompt, so 100% of its input tokens are counted in `total_tokens`.
3. **Answer quality (`score` / `pass_rate`)** — both arms are scored deterministically against ground-truth `expected_files`, `expected_symbols`, and `expected_keywords`.

Each task and the overall run receive an honest verdict:

- **`NET POSITIVE`** — Arm B score ≥ Arm A score − 0.01 **and** Arm B saves >5% on total tokens **or** total wall time.
- **`NET NEGATIVE`** — Arm B score < Arm A score − 0.01 **or** Arm B is >5% worse on **both** total tokens and total wall time.
- **`NEUTRAL / MIXED`** — anything in between (trade-off or within ±5% noise).

Net-negative results are **first-class outcomes** — on small repos or narrow single-file tasks, a full 10k-token map can easily cost more than it saves.

## Quick Start

### 1. Offline Smoke Test (no API keys required)

Verifies harness mechanics, scoring, prep-time billing, and report generation (does **not** represent real LLM performance):

```bash
python benchmarks/run_ab.py \
  --repo . \
  --tasks benchmarks/tasks/katopsis.json \
  --runner mock \
  --runs 1
```

### 2. API Runners (strictest isolation — recommended)

API runners execute a full multi-turn read-only tool loop (`list_dir`, `glob_files`, `grep_text`, `read_file`) inside `RepoToolkit`, which hides/blocks `AI_CODEBASE_MAP.md` during Arm A and blocks `../` path traversal and `.env` files.

```bash
# OpenAI (or any OpenAI-compatible endpoint via --base-url)
export OPENAI_API_KEY="sk-..."
python benchmarks/run_ab.py \
  --repo /path/to/repo \
  --tasks benchmarks/tasks/fastapi.json \
  --runner openai \
  --model gpt-4o-mini \
  --runs 3

# Anthropic
export ANTHROPIC_API_KEY="sk-ant-..."
python benchmarks/run_ab.py \
  --repo /path/to/repo \
  --tasks benchmarks/tasks/fastapi.json \
  --runner anthropic \
  --model claude-sonnet-4-20250514 \
  --runs 3

# Gemini
export GEMINI_API_KEY="..."
python benchmarks/run_ab.py \
  --repo /path/to/repo \
  --tasks benchmarks/tasks/fastapi.json \
  --runner gemini \
  --model gemini-2.5-flash \
  --runs 3
```

Add `--use-focus` to compare Katopsis Focus Mode (`--focus` + `--hops` per task) instead of a full repo map.

### 3. CLI Wrapper Runners

Uses your existing local agent CLI login:

- `--runner claude-cli` (`claude -p <prompt> --output-format json --allowedTools Read,Glob,Grep`)
- `--runner codex-cli` (`codex exec --json --sandbox read-only <prompt>`)
- `--runner agy-cli` (`agy --output-format stream-json --disable-slash-commands -p <prompt>`)

> **Important:** CLI runners read the filesystem directly. If `AI_CODEBASE_MAP.md` already exists on disk in `--repo`, the harness emits a warning because Arm A could read it. Temporarily rename or remove `AI_CODEBASE_MAP.md` before running a CLI benchmark.

## Measuring Private / Enterprise Repos (`--anonymize`)

Want to contribute real-world numbers without exposing proprietary code, paths, repo names, or prompts? Pass `--anonymize`:

```bash
python benchmarks/run_ab.py \
  --repo /path/to/private-monorepo \
  --tasks /path/to/private_tasks.json \
  --runner openai \
  --model gpt-4o-mini \
  --runs 3 \
  --anonymize
```

Anonymized reports strip:
- `repo_name`, `root_path`, `commit_sha`
- task `prompt`, `focus`, `expected_files`, `expected_symbols`, `expected_keywords`
- raw trial `answer` strings and local warning paths

They keep:
- repo scale (`total_files`, `total_loc`), Katopsis version, runner/model, budget/cache/focus settings
- task `id` & `category`, mean/median metrics, deltas, verdict, and a canonical SHA-256 `metrics_hash`

## Writing Your Own Task Pack

Copy [`benchmarks/tasks/template.json`](tasks/template.json) and add 4+ tasks with ground-truth paths and symbols across:

- `end_to_end_trace` — e.g., frontend button → API endpoint → service → DB query
- `blast_radius` — which modules depend on a shared model/interface
- `bug_localization` — where a specific behavior or guard lives
- `onboarding` — entry points, commands, and module layers

## Outputs & Sharing Results

Reports are saved to `benchmarks/results/` (gitignored):

- `benchmark_report.json` — full structured metrics + `metrics_hash`
- `benchmark_report.md` — ready-to-paste summary table

Share both positive and negative results (anonymized if private) in [GitHub Discussions](https://github.com/PerseusArkouda/katopsis/discussions) so we can see where Katopsis genuinely helps and where it gets in the way.
