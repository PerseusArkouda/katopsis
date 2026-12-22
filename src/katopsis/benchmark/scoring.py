"""Deterministic scoring, aggregation, verdict classification, and anonymization."""

from __future__ import annotations

import hashlib
import json
import re
import statistics
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class TaskSpec:
    id: str
    category: str
    prompt: str
    focus: str = ""
    hops: int = 1
    expected_files: tuple[str, ...] = ()
    expected_symbols: tuple[str, ...] = ()
    expected_keywords: tuple[str, ...] = ()
    min_score: float = 0.8


@dataclass
class TrialResult:
    task_id: str
    category: str
    arm: str  # "naked" or "katopsis"
    run_index: int
    answer: str
    score: float
    passed: bool
    matched: list[str]
    total_expected: int
    missing: list[str]
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    total_tokens: int
    tool_calls: int
    turns: int
    prep_time_ms: float
    llm_wall_ms: float
    total_wall_ms: float
    map_tokens: int = 0
    error: str = ""


@dataclass
class TaskComparison:
    task_id: str
    category: str
    naked: dict[str, Any]
    katopsis: dict[str, Any]
    delta_tokens_pct: float
    delta_wall_ms_pct: float
    delta_tool_calls_pct: float
    delta_score: float
    verdict: str


@dataclass
class BenchmarkReport:
    schema_version: int
    anonymized: bool
    metadata: dict[str, Any]
    overall: dict[str, Any]
    tasks: list[dict[str, Any]]
    warnings: list[str] = field(default_factory=list)
    metrics_hash: str = ""
    methodology: dict[str, Any] = field(default_factory=dict)


def load_tasks(path: Path) -> list[TaskSpec]:
    """Load and validate a JSON task pack into sorted-order TaskSpec records."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    items = raw["tasks"] if isinstance(raw, dict) and "tasks" in raw else raw
    if not isinstance(items, list) or not items:
        raise ValueError(f"Task pack must contain a non-empty list of tasks: {path}")
    tasks: list[TaskSpec] = []
    seen_ids: set[str] = set()
    for idx, entry in enumerate(items):
        if not isinstance(entry, dict):
            raise TypeError(f"Task #{idx} must be a JSON object")
        task_id = str(entry.get("id", "")).strip()
        category = str(entry.get("category", "")).strip()
        prompt = str(entry.get("prompt", "")).strip()
        if not task_id or not category or not prompt:
            raise ValueError(f"Task #{idx} requires non-empty id, category, and prompt")
        if task_id in seen_ids:
            raise ValueError(f"Duplicate task id: {task_id}")
        seen_ids.add(task_id)
        tasks.append(
            TaskSpec(
                id=task_id,
                category=category,
                prompt=prompt,
                focus=str(entry.get("focus", "")).strip(),
                hops=max(0, int(entry.get("hops", 1))),
                expected_files=tuple(
                    str(x).replace("\\", "/").strip() for x in entry.get("expected_files", ()) if str(x).strip()
                ),
                expected_symbols=tuple(
                    str(x).strip() for x in entry.get("expected_symbols", ()) if str(x).strip()
                ),
                expected_keywords=tuple(
                    str(x).strip() for x in entry.get("expected_keywords", ()) if str(x).strip()
                ),
                min_score=float(entry.get("min_score", 0.8)),
            )
        )
    return tasks


def score_answer(answer: str, task: TaskSpec) -> dict[str, Any]:
    """Deterministically score an agent answer against ground-truth expectations."""
    normalized = answer.replace("\\", "/").lower()
    expected: list[tuple[str, str]] = []
    for f in task.expected_files:
        expected.append((f"file:{f}", f.replace("\\", "/").lower()))
    for s in task.expected_symbols:
        expected.append((f"symbol:{s}", s.lower()))
    for k in task.expected_keywords:
        expected.append((f"keyword:{k}", k.lower()))

    if not expected:
        passed = bool(answer.strip())
        return {
            "score": 1.0 if passed else 0.0,
            "passed": passed,
            "matched": [],
            "total": 0,
            "missing": [],
        }

    matched: list[str] = []
    missing: list[str] = []
    for label, needle in expected:
        if needle in normalized:
            matched.append(label)
        else:
            missing.append(label)

    score = round(len(matched) / len(expected), 4)
    return {
        "score": score,
        "passed": score >= task.min_score,
        "matched": matched,
        "total": len(expected),
        "missing": missing,
    }


def _pct_delta(baseline: float, candidate: float) -> float:
    if baseline == 0:
        return 0.0 if candidate == 0 else 100.0
    return round(((candidate - baseline) / baseline) * 100.0, 2)


def _stats(values: list[float], *, ndigits: int = 2) -> dict[str, float]:
    if not values:
        return {"mean": 0.0, "median": 0.0}
    return {
        "mean": round(float(statistics.fmean(values)), ndigits),
        "median": round(float(statistics.median(values)), ndigits),
    }


def _normalize_pricing(pricing: dict[str, Any] | None) -> dict[str, Any] | None:
    if not pricing:
        return None
    input_rate = max(0.0, float(pricing.get("input_per_1m") or 0.0))
    output_rate = max(0.0, float(pricing.get("output_per_1m") or 0.0))
    raw_cached = pricing.get("cached_per_1m")
    if "cached_defaulted_to_input" in pricing:
        cached_defaulted_to_input = bool(pricing["cached_defaulted_to_input"])
    else:
        cached_defaulted_to_input = raw_cached is None
    cached_rate = input_rate if raw_cached is None else max(0.0, float(raw_cached))
    if any(v > 0.0 for v in (input_rate, cached_rate, output_rate)):
        return {
            "input_per_1m": input_rate,
            "cached_per_1m": cached_rate,
            "output_per_1m": output_rate,
            "cached_defaulted_to_input": cached_defaulted_to_input,
        }
    return None


def _trial_cost_usd(trial: TrialResult, pricing: dict[str, Any]) -> float:
    uncached_in = max(0, trial.input_tokens - trial.cached_tokens)
    cached_in = max(0, trial.cached_tokens)
    out_tok = max(0, trial.output_tokens)
    return (
        uncached_in * float(pricing["input_per_1m"])
        + cached_in * float(pricing["cached_per_1m"])
        + out_tok * float(pricing["output_per_1m"])
    ) / 1_000_000.0


def _aggregate_arm(
    trials: list[TrialResult],
    pricing: dict[str, float | None] | None = None,
) -> dict[str, Any]:
    norm_pricing = _normalize_pricing(pricing)
    if not trials:
        base: dict[str, Any] = {
            "count": 0,
            "total_tokens": {"mean": 0.0, "median": 0.0},
            "input_tokens": {"mean": 0.0, "median": 0.0},
            "cached_tokens": {"mean": 0.0, "median": 0.0},
            "uncached_input_tokens": {"mean": 0.0, "median": 0.0},
            "effective_tokens": {"mean": 0.0, "median": 0.0},
            "output_tokens": {"mean": 0.0, "median": 0.0},
            "prep_time_ms": {"mean": 0.0, "median": 0.0},
            "total_wall_ms": {"mean": 0.0, "median": 0.0},
            "tool_calls": {"mean": 0.0, "median": 0.0},
            "turns": {"mean": 0.0, "median": 0.0},
            "map_tokens": {"mean": 0.0, "median": 0.0},
            "score": {"mean": 0.0, "median": 0.0},
            "efficiency_per_1k_uncached": 0.0,
            "pass_rate": 0.0,
            "passed_count": 0,
            "uncached_tokens_per_passed_task": None,
            "error_count": 0,
        }
        if norm_pricing is not None:
            base["cost_usd"] = {"mean": 0.0, "median": 0.0, "total": 0.0}
            base["cost_per_passed_task_usd"] = None
            base["cost_per_score_point_usd"] = None
        return base

    effective_list = [float(max(0, t.input_tokens - t.cached_tokens) + t.output_tokens) for t in trials]
    eff_stats = _stats(effective_list)
    score_stats = _stats([float(t.score) for t in trials], ndigits=4)
    eff_per_1k = (
        round(score_stats["mean"] / (eff_stats["mean"] / 1000.0), 4)
        if eff_stats["mean"] > 0
        else 0.0
    )
    passed_count = sum(1 for t in trials if t.passed)
    uncached_per_passed: float | None = (
        round(sum(effective_list) / passed_count, 1) if passed_count > 0 else None
    )
    result: dict[str, Any] = {
        "count": len(trials),
        "total_tokens": _stats([float(t.total_tokens) for t in trials]),
        "input_tokens": _stats([float(t.input_tokens) for t in trials]),
        "cached_tokens": _stats([float(t.cached_tokens) for t in trials]),
        "uncached_input_tokens": _stats([float(max(0, t.input_tokens - t.cached_tokens)) for t in trials]),
        "effective_tokens": eff_stats,
        "output_tokens": _stats([float(t.output_tokens) for t in trials]),
        "prep_time_ms": _stats([float(t.prep_time_ms) for t in trials]),
        "total_wall_ms": _stats([float(t.total_wall_ms) for t in trials]),
        "tool_calls": _stats([float(t.tool_calls) for t in trials]),
        "turns": _stats([float(t.turns) for t in trials]),
        "map_tokens": _stats([float(t.map_tokens) for t in trials]),
        "score": score_stats,
        "efficiency_per_1k_uncached": eff_per_1k,
        "pass_rate": round(passed_count / len(trials), 4),
        "passed_count": passed_count,
        "uncached_tokens_per_passed_task": uncached_per_passed,
        "error_count": sum(1 for t in trials if t.error),
    }
    if norm_pricing is not None:
        costs = [_trial_cost_usd(t, norm_pricing) for t in trials]
        total_cost = sum(costs)
        sum_scores = sum(float(t.score) for t in trials)
        result["cost_usd"] = {
            "mean": round(float(statistics.fmean(costs)), 6),
            "median": round(float(statistics.median(costs)), 6),
            "total": round(total_cost, 6),
        }
        result["cost_per_passed_task_usd"] = (
            round(total_cost / passed_count, 6) if passed_count > 0 else None
        )
        result["cost_per_score_point_usd"] = (
            round(total_cost / sum_scores, 6) if sum_scores > 0 else None
        )
    return result


def classify_verdict(naked_agg: dict[str, Any], katopsis_agg: dict[str, Any]) -> str:
    """Classify paired A/B outcome fairly including prep overhead, errors, and quality."""
    n_count = int(naked_agg.get("count", 0))
    k_count = int(katopsis_agg.get("count", 0))
    n_err = int(naked_agg.get("error_count", 0))
    k_err = int(katopsis_agg.get("error_count", 0))
    if (n_count > 0 and n_err >= n_count) or (k_count > 0 and k_err >= k_count):
        return "ERROR / INVALID"

    n_score = float(naked_agg["score"]["mean"])
    k_score = float(katopsis_agg["score"]["mean"])
    n_tokens = float(naked_agg["total_tokens"]["mean"])
    k_tokens = float(katopsis_agg["total_tokens"]["mean"])
    n_wall = float(naked_agg["total_wall_ms"]["mean"])
    k_wall = float(katopsis_agg["total_wall_ms"]["mean"])

    if k_score >= n_score + 0.15 and n_score < 0.80:
        return "NET POSITIVE"
    if k_score >= n_score - 0.01 and (
        (n_tokens > 0 and k_tokens < n_tokens * 0.95)
        or (n_wall > 0 and k_wall < n_wall * 0.95)
    ):
        return "NET POSITIVE"
    if k_score < n_score - 0.01:
        return "NET NEGATIVE"
    if (
        n_tokens > 0
        and n_wall > 0
        and k_tokens > n_tokens * 1.05
        and k_wall > n_wall * 1.05
    ):
        if k_score >= n_score + 0.05:
            return "NEUTRAL / MIXED"
        return "NET NEGATIVE"
    return "NEUTRAL / MIXED"


def _compute_metrics_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _build_methodology(runner: str, use_focus: bool, isolate_cli_map: bool) -> dict[str, Any]:
    """Return self-contained methodology notes so any AI can interpret a report standalone."""
    runner_key = runner.strip().lower()
    if runner_key in {"agy-cli", "claude-cli", "codex-cli"}:
        runner_type = "cli"
        if isolate_cli_map:
            arm_a_protocol = (
                "Existing Katopsis-generated AI_CODEBASE_MAP.md was temporarily hidden on disk "
                "during Arm A, generated freshly for Arm B, and restored afterwards."
            )
            arm_a_map_isolated = True
        else:
            arm_a_protocol = (
                "CLI runner had direct read access to the workspace on disk "
                "(AI_CODEBASE_MAP.md was not hidden during Arm A)."
            )
            arm_a_map_isolated = False
    elif runner_key == "mock":
        runner_type = "mock"
        arm_a_protocol = (
            "Offline deterministic mock runner verifying harness mechanics only "
            "(not a real LLM measurement)."
        )
        arm_a_map_isolated = True
    else:
        runner_type = "api"
        arm_a_protocol = (
            "AI_CODEBASE_MAP.md is hidden from Arm A via sandboxed read-only RepoToolkit "
            "(list_dir, glob_files, grep_search, read_file)."
        )
        arm_a_map_isolated = True

    return {
        "runner_type": runner_type,
        "arm_a_map_isolated": arm_a_map_isolated,
        "arm_a_protocol": arm_a_protocol,
        "arm_b_context_mode": "focus_slice" if use_focus else "full_map",
        "arm_b_map_role": "supplemental_orientation_not_sole_source_of_truth",
        "arm_b_prompt_wrapper": (
            "Below is a deterministic Katopsis codebase map for this repository.\n"
            "Treat it as a routing index, not a substitute for missing files: use it directly when it covers "
            "the requested paths, symbols, commands, routes, or dependencies, and check the live repo with "
            "read-only tools if anything needed is absent, looks stale, or requires line-level detail.\n\n"
            "<codebase_map>\n...\n</codebase_map>\n\n"
            "Task:\n<task_prompt>"
        ),
        "cost_accounting": (
            "100% of Katopsis map generation time (Map Prep Time) is billed to Arm B Total Wall Time, "
            "and 100% of map tokens (Map Size) are included in Arm B token counts."
        ),
        "token_definitions": {
            "total_tokens": "input_tokens (uncached + cached) + output_tokens",
            "effective_tokens": "max(0, input_tokens - cached_tokens) + output_tokens",
            "efficiency_per_1k_uncached": "mean_score / (mean_effective_tokens / 1000.0) (higher is better)",
        },
        "scoring_method": (
            "Deterministic case-insensitive substring recall over ground-truth expectations "
            "(expected_files + expected_symbols + expected_keywords), scored 0.00 to 1.00. "
            "A trial passes when score >= min_score (default 0.80)."
        ),
        "verdict_rules": (
            "ERROR / INVALID if all trials in either arm errored; "
            "NET POSITIVE if quality rescue (score_B >= score_A + 0.15 while score_A < 0.80) "
            "or quality parity (score_B >= score_A - 0.01) with >=5% lower total tokens or wall time; "
            "NET NEGATIVE if quality drops >0.01 or both total tokens and wall time increase >5% "
            "without >=0.05 quality gain; otherwise NEUTRAL / MIXED."
        ),
    }


def _truncate_answer(text: str, limit: int = 1200) -> str:
    cleaned = text.strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[:limit].rstrip() + f"\n... [truncated {len(cleaned) - limit} chars]"


def _md_fence(text: str) -> str:
    longest = max((len(m.group(0)) for m in re.finditer(r"`+", text)), default=0)
    return "`" * max(4, longest + 1)


def aggregate_report(
    *,
    repo_name: str,
    root_path: str,
    commit_sha: str,
    total_files: int,
    total_loc: int,
    runner: str,
    model: str,
    katopsis_version: str,
    budget_tokens: int,
    use_cache: bool,
    use_focus: bool,
    runs: int,
    tasks: list[TaskSpec],
    trials: list[TrialResult],
    warnings: list[str] | None = None,
    anonymize: bool = False,
    isolate_cli_map: bool = False,
    resolved_model: str = "",
    effort: str = "",
    cli_version: str = "",
    pricing: dict[str, float | None] | None = None,
    stale_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Aggregate paired trials into a deterministic, optionally anonymized report dict."""
    norm_pricing = _normalize_pricing(pricing)
    methodology = _build_methodology(runner, use_focus, isolate_cli_map)
    naked_all = [t for t in trials if t.arm == "naked"]
    katopsis_all = [t for t in trials if t.arm == "katopsis"]
    naked_overall = _aggregate_arm(naked_all, pricing=norm_pricing)
    katopsis_overall = _aggregate_arm(katopsis_all, pricing=norm_pricing)
    overall_verdict = classify_verdict(naked_overall, katopsis_overall)

    task_entries: list[dict[str, Any]] = []
    for task in tasks:
        n_trials = [t for t in trials if t.task_id == task.id and t.arm == "naked"]
        k_trials = [t for t in trials if t.task_id == task.id and t.arm == "katopsis"]
        n_agg = _aggregate_arm(n_trials, pricing=norm_pricing)
        k_agg = _aggregate_arm(k_trials, pricing=norm_pricing)
        entry: dict[str, Any] = {
            "task_id": task.id,
            "category": task.category,
            "expected_count": (
                len(task.expected_files) + len(task.expected_symbols) + len(task.expected_keywords)
            ),
            "min_score": task.min_score,
            "naked": n_agg,
            "katopsis": k_agg,
            "delta_tokens_pct": _pct_delta(n_agg["total_tokens"]["mean"], k_agg["total_tokens"]["mean"]),
            "delta_uncached_tokens_pct": _pct_delta(
                n_agg["effective_tokens"]["mean"],
                k_agg["effective_tokens"]["mean"],
            ),
            "delta_wall_ms_pct": _pct_delta(n_agg["total_wall_ms"]["mean"], k_agg["total_wall_ms"]["mean"]),
            "delta_tool_calls_pct": _pct_delta(n_agg["tool_calls"]["mean"], k_agg["tool_calls"]["mean"]),
            "delta_score": round(k_agg["score"]["mean"] - n_agg["score"]["mean"], 4),
            "delta_efficiency_pct": _pct_delta(
                n_agg["efficiency_per_1k_uncached"],
                k_agg["efficiency_per_1k_uncached"],
            ),
            "verdict": classify_verdict(n_agg, k_agg),
        }
        if not anonymize:
            entry["prompt"] = task.prompt
            entry["focus"] = task.focus
            entry["expected_files"] = list(task.expected_files)
            entry["expected_symbols"] = list(task.expected_symbols)
            entry["expected_keywords"] = list(task.expected_keywords)
            entry["trials"] = [asdict(t) for t in sorted(n_trials + k_trials, key=lambda r: (r.arm, r.run_index))]
        task_entries.append(entry)

    metadata: dict[str, Any] = {
        "runner": runner,
        "runner_type": methodology["runner_type"],
        "model": model,
        "katopsis_version": katopsis_version,
        "budget_tokens": budget_tokens,
        "use_cache": use_cache,
        "use_focus": use_focus,
        "arm_b_context_mode": methodology["arm_b_context_mode"],
        "isolate_cli_map": isolate_cli_map,
        "runs_per_task": runs,
        "total_files": total_files,
        "total_loc": total_loc,
        "task_count": len(tasks),
    }
    if resolved_model:
        metadata["resolved_model"] = resolved_model
    if effort:
        metadata["effort"] = effort
    if cli_version:
        metadata["cli_version"] = cli_version
    if norm_pricing is not None:
        metadata["pricing"] = norm_pricing
    if stale_info is not None:
        if anonymize:
            metadata["staleness"] = {
                k: v for k, v in stale_info.items() if k not in {"affected_expected_files", "renamed_files"}
            }
        else:
            metadata["staleness"] = dict(stale_info)
    if not anonymize:
        metadata["repo_name"] = repo_name
        metadata["root_path"] = root_path
        metadata["commit_sha"] = commit_sha

    overall: dict[str, Any] = {
        "naked": naked_overall,
        "katopsis": katopsis_overall,
        "delta_tokens_pct": _pct_delta(naked_overall["total_tokens"]["mean"], katopsis_overall["total_tokens"]["mean"]),
        "delta_uncached_tokens_pct": _pct_delta(
            naked_overall["effective_tokens"]["mean"],
            katopsis_overall["effective_tokens"]["mean"],
        ),
        "delta_wall_ms_pct": _pct_delta(
            naked_overall["total_wall_ms"]["mean"],
            katopsis_overall["total_wall_ms"]["mean"],
        ),
        "delta_tool_calls_pct": _pct_delta(
            naked_overall["tool_calls"]["mean"],
            katopsis_overall["tool_calls"]["mean"],
        ),
        "delta_score": round(katopsis_overall["score"]["mean"] - naked_overall["score"]["mean"], 4),
        "delta_efficiency_pct": _pct_delta(
            naked_overall["efficiency_per_1k_uncached"],
            katopsis_overall["efficiency_per_1k_uncached"],
        ),
        "verdict": overall_verdict,
    }
    if norm_pricing is not None:
        overall["delta_cost_pct"] = _pct_delta(
            naked_overall["cost_usd"]["total"],
            katopsis_overall["cost_usd"]["total"],
        )
        n_cp = naked_overall.get("cost_per_passed_task_usd")
        k_cp = katopsis_overall.get("cost_per_passed_task_usd")
        overall["delta_cost_per_passed_pct"] = (
            _pct_delta(n_cp, k_cp) if n_cp is not None and k_cp is not None else None
        )

    hash_basis = {
        "metadata": {
            "runner": runner,
            "model": model,
            "katopsis_version": katopsis_version,
            "total_files": total_files,
            "total_loc": total_loc,
            "budget_tokens": budget_tokens,
            "use_cache": use_cache,
            "use_focus": use_focus,
            "runs_per_task": runs,
        },
        "overall": overall,
        "tasks": [
            {
                "task_id": t["task_id"],
                "category": t["category"],
                "naked": t["naked"],
                "katopsis": t["katopsis"],
                "verdict": t["verdict"],
            }
            for t in task_entries
        ],
    }

    extra_warnings = list(warnings or [])
    if (
        naked_overall["count"] > 0
        and naked_overall["score"]["mean"] == 0.0
        and naked_overall["turns"]["mean"] <= 1.0
    ):
        early_warn = (
            "Arm A (Naked) scored 0.000 with <=1.0 mean LLM turns (likely blocked or terminated early); "
            "token and wall-time deltas against Arm A are not apples-to-apples."
        )
        if early_warn not in extra_warnings:
            extra_warnings.append(early_warn)

    report = BenchmarkReport(
        schema_version=1,
        anonymized=anonymize,
        metadata=metadata,
        overall=overall,
        tasks=task_entries,
        warnings=(
            [
                (
                    "Anonymous mode active: repo identifiers, prompts, expectations, and raw answers removed. "
                    "Disable anonymize locally to include per-task prompts, rubrics, and raw answers for deep AI diagnosis."
                ),
                *extra_warnings,
            ]
            if anonymize
            else extra_warnings
        ),
        metrics_hash=_compute_metrics_hash(hash_basis),
        methodology=methodology,
    )
    return asdict(report)


def render_report_markdown(report: dict[str, Any]) -> str:
    """Render a deterministic, self-contained Markdown report ready for AI analysis."""
    meta = report["metadata"]
    ov = report["overall"]
    n_ov = ov["naked"]
    k_ov = ov["katopsis"]
    zero_stat = {"mean": 0.0, "median": 0.0}
    methodology = report.get("methodology") or {}
    isolation_label = (
        "isolated (Arm A could not read AI_CODEBASE_MAP.md)"
        if methodology.get("arm_a_map_isolated")
        else ("not isolated (CLI had direct disk access)" if "arm_a_map_isolated" in methodology else "unknown")
    )

    title = (
        "# Katopsis Paired A/B Benchmark Report (Anonymized)"
        if report.get("anonymized")
        else f"# Katopsis Paired A/B Benchmark Report - `{meta.get('repo_name', 'repo')}`"
    )
    n_eff_score = n_ov.get("efficiency_per_1k_uncached", 0.0)
    k_eff_score = k_ov.get("efficiency_per_1k_uncached", 0.0)
    eff_delta_str = (
        "n/a (baseline 0)"
        if n_eff_score == 0.0 and k_eff_score > 0.0
        else f"{ov.get('delta_efficiency_pct', 0.0):+.2f}%"
    )
    n_tok_passed = n_ov.get("uncached_tokens_per_passed_task")
    k_tok_passed = k_ov.get("uncached_tokens_per_passed_task")
    n_tok_passed_str = f"{n_tok_passed:,.1f}" if n_tok_passed is not None else "n/a (0 passed)"
    k_tok_passed_str = f"{k_tok_passed:,.1f}" if k_tok_passed is not None else "n/a (0 passed)"
    tok_passed_delta = (
        f"{_pct_delta(n_tok_passed, k_tok_passed):+.2f}%"
        if n_tok_passed is not None and k_tok_passed is not None
        else "-"
    )

    lines = [
        title,
        "",
        "## Setup",
        f"- **Runner / Model:** `{meta['runner']}` / `{meta['model'] or 'default'}`",
    ]
    meta_extras: list[str] = []
    if meta.get("resolved_model"):
        meta_extras.append(f"**Resolved Model:** `{meta['resolved_model']}`")
    if meta.get("effort"):
        meta_extras.append(f"**Effort:** `{meta['effort']}`")
    if meta.get("cli_version"):
        meta_extras.append(f"**CLI Version:** `{meta['cli_version']}`")
    if meta_extras:
        lines.append("- " + " | ".join(meta_extras))
    if meta.get("staleness"):
        st = meta["staleness"]
        lines.append(
            f"- **Stale Map Ref:** `{st.get('ref', '')}` (`{st.get('resolved_sha', '')}`) | "
            f"**Drift:** +{st.get('added', 0)} ~{st.get('modified', 0)} -{st.get('deleted', 0)} "
            f"R{st.get('renamed', 0)} | "
            f"**Expected Files Affected:** {st.get('expected_files_affected', 0)}/{st.get('expected_files_total', 0)} | "
            f"**Dirty Tree:** `{st.get('working_tree_dirty', False)}` | "
            f"**git_context_omitted:** `{st.get('git_context_omitted', True)}`"
        )
    lines.extend(
        [
            f"- **Katopsis Version:** `{meta['katopsis_version']}`",
            f"- **Repo Scale:** {meta['total_files']:,} files, {meta['total_loc']:,} LOC",
            f"- **Budget:** {meta['budget_tokens']:,} tokens | **Cache:** `{meta['use_cache']}` | **Focus:** `{meta['use_focus']}` | **Runs/Task:** {meta['runs_per_task']}",
            f"- **Map Isolation (Arm A):** {isolation_label}",
            f"- **Overall Verdict:** **{ov['verdict']}**",
            f"- **Metrics SHA-256:** `{report['metrics_hash']}`",
            "",
            "## Overall Summary (Mean / Median)",
            "",
            "| Metric | Naked Agent (Arm A) | Katopsis Agent (Arm B) | Delta |",
            "| :--- | ---: | ---: | ---: |",
            f"| Total Tokens | {n_ov['total_tokens']['mean']:.1f} / {n_ov['total_tokens']['median']:.1f} | {k_ov['total_tokens']['mean']:.1f} / {k_ov['total_tokens']['median']:.1f} | {ov['delta_tokens_pct']:+.2f}% |",
            f"| Input Tokens | {n_ov['input_tokens']['mean']:.1f} / {n_ov['input_tokens']['median']:.1f} | {k_ov['input_tokens']['mean']:.1f} / {k_ov['input_tokens']['median']:.1f} | - |",
            f"| Cached Input Tokens | {n_ov['cached_tokens']['mean']:.1f} / {n_ov['cached_tokens']['median']:.1f} | {k_ov['cached_tokens']['mean']:.1f} / {k_ov['cached_tokens']['median']:.1f} | - |",
            f"| Effective (Uncached) Tokens | {n_ov['effective_tokens']['mean']:.1f} / {n_ov['effective_tokens']['median']:.1f} | {k_ov['effective_tokens']['mean']:.1f} / {k_ov['effective_tokens']['median']:.1f} | {ov['delta_uncached_tokens_pct']:+.2f}% |",
            f"| Output Tokens | {n_ov['output_tokens']['mean']:.1f} / {n_ov['output_tokens']['median']:.1f} | {k_ov['output_tokens']['mean']:.1f} / {k_ov['output_tokens']['median']:.1f} | - |",
            f"| Map Size (est. tokens) | 0.0 / 0.0 | {k_ov.get('map_tokens', zero_stat)['mean']:.1f} / {k_ov.get('map_tokens', zero_stat)['median']:.1f} | billed to Arm B |",
            f"| Map Prep Time (ms) | 0.0 / 0.0 | {k_ov['prep_time_ms']['mean']:.1f} / {k_ov['prep_time_ms']['median']:.1f} | billed to Arm B |",
            f"| Total Wall Time (ms) | {n_ov['total_wall_ms']['mean']:.1f} / {n_ov['total_wall_ms']['median']:.1f} | {k_ov['total_wall_ms']['mean']:.1f} / {k_ov['total_wall_ms']['median']:.1f} | {ov['delta_wall_ms_pct']:+.2f}% |",
            f"| Tool Calls | {n_ov['tool_calls']['mean']:.2f} / {n_ov['tool_calls']['median']:.2f} | {k_ov['tool_calls']['mean']:.2f} / {k_ov['tool_calls']['median']:.2f} | {ov['delta_tool_calls_pct']:+.2f}% |",
            f"| LLM Turns | {n_ov.get('turns', zero_stat)['mean']:.2f} / {n_ov.get('turns', zero_stat)['median']:.2f} | {k_ov.get('turns', zero_stat)['mean']:.2f} / {k_ov.get('turns', zero_stat)['median']:.2f} | - |",
            f"| Score | {n_ov['score']['mean']:.3f} / {n_ov['score']['median']:.3f} | {k_ov['score']['mean']:.3f} / {k_ov['score']['median']:.3f} | {ov['delta_score']:+.3f} |",
            f"| Pass Rate | {n_ov['pass_rate'] * 100:.1f}% | {k_ov['pass_rate'] * 100:.1f}% | - |",
            f"| Uncached Tokens / Passed Task | {n_tok_passed_str} | {k_tok_passed_str} | {tok_passed_delta} |",
            f"| Efficiency (Score / 1K Uncached) | {n_eff_score:.4f} | {k_eff_score:.4f} | {eff_delta_str} |",
        ]
    )
    if meta.get("pricing") and "cost_usd" in n_ov and "cost_usd" in k_ov:
        n_cost = n_ov["cost_usd"]
        k_cost = k_ov["cost_usd"]
        n_cp = n_ov.get("cost_per_passed_task_usd")
        k_cp = k_ov.get("cost_per_passed_task_usd")
        n_cp_str = f"${n_cp:.6f}" if n_cp is not None else "n/a (0 passed)"
        k_cp_str = f"${k_cp:.6f}" if k_cp is not None else "n/a (0 passed)"
        cp_delta = (
            f"{ov['delta_cost_per_passed_pct']:+.2f}%"
            if ov.get("delta_cost_per_passed_pct") is not None
            else "-"
        )
        lines.extend(
            [
                f"| Estimated Cost (USD, total / mean) | ${n_cost['total']:.6f} / ${n_cost['mean']:.6f} | ${k_cost['total']:.6f} / ${k_cost['mean']:.6f} | {ov.get('delta_cost_pct', 0.0):+.2f}% |",
                f"| Cost / Passed Task (USD) | {n_cp_str} | {k_cp_str} | {cp_delta} |",
            ]
        )
    lines.extend(
        [
            "",
            "## Per-Task Breakdown",
            "",
            "| Task | Category | Items | Total Tokens (A -> B) | Uncached Tokens (A -> B) | Wall ms (A -> B) | Tools / Turns (A -> B) | Score (A -> B) | Verdict |",
            "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- |",
        ]
    )
    for task in report["tasks"]:
        nt = task["naked"]
        kt = task["katopsis"]
        n_eff = nt.get("effective_tokens", zero_stat)["mean"]
        k_eff = kt.get("effective_tokens", zero_stat)["mean"]
        delta_eff = task.get("delta_uncached_tokens_pct", _pct_delta(n_eff, k_eff))
        n_turns = nt.get("turns", zero_stat)["mean"]
        k_turns = kt.get("turns", zero_stat)["mean"]
        items_str = str(task.get("expected_count", "-"))
        lines.append(
            f"| `{task['task_id']}` | `{task['category']}` | {items_str} "
            f"| {nt['total_tokens']['mean']:.0f} -> {kt['total_tokens']['mean']:.0f} ({task['delta_tokens_pct']:+.1f}%) "
            f"| {n_eff:.0f} -> {k_eff:.0f} ({delta_eff:+.1f}%) "
            f"| {nt['total_wall_ms']['mean']:.0f} -> {kt['total_wall_ms']['mean']:.0f} ({task['delta_wall_ms_pct']:+.1f}%) "
            f"| {nt['tool_calls']['mean']:.1f}/{n_turns:.1f} -> {kt['tool_calls']['mean']:.1f}/{k_turns:.1f} "
            f"| {nt['score']['mean']:.3f} -> {kt['score']['mean']:.3f} "
            f"| **{task['verdict']}** |"
        )

    if methodology:
        tok_defs = methodology.get("token_definitions") or {}
        lines.extend(
            [
                "",
                "## Methodology & Metric Definitions",
                f"- **Arm A (Naked Agent):** {methodology.get('arm_a_protocol', '')}",
                (
                    f"- **Arm B (Katopsis Agent):** Context mode `{methodology.get('arm_b_context_mode', 'full_map')}`. "
                    "The deterministic codebase map is provided as a routing index (NOT a substitute for missing files); "
                    "the agent uses it directly when sufficient and checks the live repo with read-only tools if anything "
                    "needed is absent, looks stale, or requires line-level detail."
                ),
                f"- **Cost Accounting:** {methodology.get('cost_accounting', '')}",
                (
                    f"- **Token Definitions:** `total_tokens` = {tok_defs.get('total_tokens', '')}; "
                    f"`effective_tokens` (uncached + output) = {tok_defs.get('effective_tokens', '')}; "
                    f"`efficiency_per_1k_uncached` = {tok_defs.get('efficiency_per_1k_uncached', '')}."
                ),
                f"- **Scoring Method:** {methodology.get('scoring_method', '')}",
                f"- **Verdict Rules:** {methodology.get('verdict_rules', '')}",
            ]
        )

    warnings = report.get("warnings") or []
    if warnings:
        lines.extend(["", "## Notes & Warnings"])
        for w in warnings:
            lines.append(f"- {w}")

    if not report.get("anonymized"):
        diag_tasks = [t for t in report["tasks"] if t.get("prompt") or t.get("trials")]
        if diag_tasks:
            lines.extend(["", "## Diagnostic Details (Full Mode)"])
            for task in diag_tasks:
                lines.extend(["", f"### `{task['task_id']}` (`{task['category']}`)"])
                if task.get("prompt"):
                    lines.append(f"- **Prompt:** {task['prompt']}")
                if task.get("focus"):
                    lines.append(f"- **Focus Query:** `{task['focus']}`")
                min_score = task.get("min_score", 0.8)
                exp_files = task.get("expected_files") or []
                exp_syms = task.get("expected_symbols") or []
                exp_kws = task.get("expected_keywords") or []
                lines.append(f"- **Scoring Rubric (`min_score` = {min_score:.2f}):**")
                lines.append(
                    "  - `expected_files`: "
                    + (", ".join(f"`{x}`" for x in exp_files) if exp_files else "none")
                )
                lines.append(
                    "  - `expected_symbols`: "
                    + (", ".join(f"`{x}`" for x in exp_syms) if exp_syms else "none")
                )
                lines.append(
                    "  - `expected_keywords`: "
                    + (", ".join(f"`{x}`" for x in exp_kws) if exp_kws else "none")
                )
                sorted_trials = sorted(
                    task.get("trials") or [],
                    key=lambda r: (int(r.get("run_index", 1)), 0 if r.get("arm") == "naked" else 1),
                )
                for trial in sorted_trials:
                    arm_label = "Arm A (Naked)" if trial.get("arm") == "naked" else "Arm B (Katopsis)"
                    pass_label = "PASS" if trial.get("passed") else "FAIL"
                    in_tok = int(trial.get("input_tokens", 0))
                    cached = int(trial.get("cached_tokens", 0))
                    out_tok = int(trial.get("output_tokens", 0))
                    tot_tok = int(trial.get("total_tokens", 0))
                    eff_tok = max(0, in_tok - cached) + out_tok
                    matched = trial.get("matched") or []
                    missing = trial.get("missing") or []
                    extra = ""
                    if trial.get("arm") == "katopsis":
                        extra = (
                            f", prep {float(trial.get('prep_time_ms', 0.0)):.1f} ms"
                            f", map {int(trial.get('map_tokens', 0))} tok"
                        )
                    lines.append(
                        f"- **Run {trial.get('run_index', 1)} - {arm_label}:** "
                        f"{pass_label}, score {float(trial.get('score', 0.0)):.2f} "
                        f"({len(matched)}/{int(trial.get('total_expected', 0))}), "
                        f"tokens {tot_tok} (uncached {eff_tok}, cached {cached}, out {out_tok}), "
                        f"wall {float(trial.get('total_wall_ms', 0.0)):.1f} ms{extra}, "
                        f"tools {int(trial.get('tool_calls', 0))}, turns {int(trial.get('turns', 0))}"
                    )
                    lines.append(
                        "  - **Matched:** "
                        + (", ".join(f"`{m}`" for m in matched) if matched else "none")
                    )
                    lines.append(
                        "  - **Missing:** "
                        + (", ".join(f"`{m}`" for m in missing) if missing else "none")
                    )
                    if trial.get("error"):
                        lines.append(f"  - **Error:** `{trial['error']}`")
                    excerpt = _truncate_answer(str(trial.get("answer") or ""), limit=1200)
                    fence = _md_fence(excerpt)
                    lines.append("  - **Answer:**")
                    lines.append(f"    {fence}text")
                    for ans_line in (excerpt.splitlines() or ["(empty response)"]):
                        lines.append(f"    {ans_line}")
                    lines.append(f"    {fence}")

    return "\n".join(lines) + "\n"
