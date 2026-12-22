"""Run paired A/B benchmarks comparing Naked Agent (Arm A) vs Katopsis Agent (Arm B).

Usage:
    python benchmarks/run_ab.py --repo . --tasks benchmarks/tasks/katopsis.json --runner mock
    python benchmarks/run_ab.py --repo . --auto-tasks --runner gemini --model gemini-3.1-flash-lite
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from katopsis.benchmark.harness import CLI_RUNNERS, run_benchmark
from katopsis.benchmark.runners import build_runner
from katopsis.benchmark.scoring import load_tasks
from katopsis.benchmark.task_gen import generate_auto_tasks
from katopsis.engine import ScanConfig, scan_codebase

__all__ = ["CLI_RUNNERS", "build_parser", "main", "run_benchmark"]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_ab.py",
        description="Paired A/B benchmark: Naked Agent (Arm A) vs Katopsis Agent (Arm B).",
    )
    parser.add_argument("--repo", default=".", help="Path to target repository (default: .)")
    parser.add_argument(
        "--tasks",
        default="",
        help="Path to task pack JSON file (if omitted, tasks are auto-generated from the repo)",
    )
    parser.add_argument(
        "--auto-tasks",
        action="store_true",
        help="Auto-generate grounded benchmark tasks directly from the repository structure",
    )
    parser.add_argument(
        "--runner",
        default="mock",
        choices=("openai", "anthropic", "gemini", "agy-cli", "claude-cli", "codex-cli", "mock"),
        help="Agent runner backend (default: mock)",
    )
    parser.add_argument("--model", default="", help="Model name override for the runner")
    parser.add_argument(
        "--effort",
        default="",
        help="Optional reasoning effort passed explicitly to CLI runners (e.g. low, medium, high)",
    )
    parser.add_argument("--base-url", default="", help="OpenAI-compatible base URL override")
    parser.add_argument(
        "--stale-ref",
        default="",
        help="Git ref (e.g. HEAD~20) used via read-only git archive to feed a stale map to Arm B",
    )
    parser.add_argument(
        "--price-input",
        type=float,
        default=0.0,
        help="Optional uncached input price in USD per 1M tokens",
    )
    parser.add_argument(
        "--price-cached",
        type=float,
        default=None,
        help="Optional cached input price in USD per 1M tokens (defaults to --price-input when omitted)",
    )
    parser.add_argument(
        "--price-output",
        type=float,
        default=0.0,
        help="Optional output price in USD per 1M tokens",
    )
    parser.add_argument("--runs", type=int, default=1, help="Number of paired runs per task (default: 1)")
    parser.add_argument("--budget", type=int, default=10_000, help="Katopsis token budget (default: 10000)")
    parser.add_argument("--max-turns", type=int, default=15, help="Max LLM tool turns per task (default: 15)")
    parser.add_argument(
        "--use-cache",
        action="store_true",
        help="Allow Katopsis incremental cache (default: cold scan for fair overhead billing)",
    )
    parser.add_argument(
        "--use-focus",
        action="store_true",
        help="Use each task's optional 'focus' query to generate a focused Katopsis slice",
    )
    parser.add_argument(
        "--anonymize",
        action="store_true",
        help="Strip repo name, paths, commit SHA, prompts, expectations, and raw answers for sharing",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress live per-step progress output",
    )
    parser.add_argument(
        "--isolate-map",
        action="store_true",
        help="For CLI runners, temporarily hide an existing Katopsis AI_CODEBASE_MAP.md during Arm A and restore it afterwards",
    )
    parser.add_argument(
        "--out-dir",
        default=str(Path("benchmarks") / "results"),
        help="Output directory for benchmark_report.json and benchmark_report.md",
    )
    return parser


def _cli_progress(event: dict[str, Any]) -> None:
    kind = event.get("event")
    if kind == "start":
        model_label = event.get("model") or "default"
        print(
            f"Starting benchmark: {event['task_count']} tasks x {event['runs']} run(s) "
            f"({event['total_steps']} steps) via {event['runner']} / {model_label}",
            flush=True,
        )
        return
    if kind == "step_start":
        arm_label = "Arm A (Naked)" if event.get("arm") == "naked" else "Arm B (Katopsis)"
        print(
            f"[{event['step']:>2}/{event['total_steps']:<2} {event['percent']:>3}%] "
            f"Run {event['run_index']}/{event['runs']} | {event['task_id']} | {arm_label}...",
            flush=True,
        )
        return
    if kind == "step_done":
        err = f" | ERROR: {event['error'][:80]}" if event.get("error") else ""
        prep = f" (prep {event['prep_time_ms']:.0f}ms)" if event.get("arm") == "katopsis" else ""
        print(
            f"           -> done in {event['wall_ms']:,.0f}ms{prep} | "
            f"{event['total_tokens']:,} tok ({event['uncached_tokens']:,} uncached) | "
            f"{event['tool_calls']} tools | score {event['score']:.2f}{err}",
            flush=True,
        )
        return
    if kind == "cancelled":
        print(f"Benchmark cancelled at step {event['step']}/{event['total_steps']}.", flush=True)


def _format_terminal_summary(report: dict[str, Any]) -> str:
    ov = report["overall"]
    n_ov = ov["naked"]
    k_ov = ov["katopsis"]
    lines = [
        f"Verdict: {ov['verdict']} (metrics_hash: {report['metrics_hash'][:12]})",
        f"  Tokens   - Naked: {n_ov['total_tokens']['mean']:.0f} | Katopsis: {k_ov['total_tokens']['mean']:.0f} ({ov['delta_tokens_pct']:+.2f}%)",
        f"  Uncached - Naked: {n_ov['effective_tokens']['mean']:.0f} | Katopsis: {k_ov['effective_tokens']['mean']:.0f} ({ov['delta_uncached_tokens_pct']:+.2f}%)",
        f"  Wall ms  - Naked: {n_ov['total_wall_ms']['mean']:.0f} | Katopsis: {k_ov['total_wall_ms']['mean']:.0f} ({ov['delta_wall_ms_pct']:+.2f}%, includes {k_ov['prep_time_ms']['mean']:.1f}ms map prep)",
        f"  Tools    - Naked: {n_ov['tool_calls']['mean']:.2f} | Katopsis: {k_ov['tool_calls']['mean']:.2f} ({ov['delta_tool_calls_pct']:+.2f}%)",
        f"  Score    - Naked: {n_ov['score']['mean']:.3f} | Katopsis: {k_ov['score']['mean']:.3f} ({ov['delta_score']:+.3f})",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    repo = Path(args.repo).resolve()

    if args.tasks and not args.auto_tasks:
        tasks = load_tasks(Path(args.tasks))
    else:
        if not args.quiet:
            print(f"Auto-generating grounded tasks from {repo.name}...", flush=True)
        cmap = scan_codebase(
            ScanConfig(
                root=repo,
                budget_tokens=args.budget,
                include_git=False,
                use_cache=args.use_cache,
            )
        )
        tasks = generate_auto_tasks(cmap)
        if not tasks:
            raise SystemExit(f"Could not generate any benchmark tasks for {repo}")

    runner = build_runner(args.runner, model=args.model, base_url=args.base_url, effort=args.effort)
    pricing: dict[str, float | None] | None = None
    if args.price_input > 0 or (args.price_cached is not None and args.price_cached > 0) or args.price_output > 0:
        pricing = {
            "input_per_1m": args.price_input,
            "cached_per_1m": args.price_cached,
            "output_per_1m": args.price_output,
        }
    out_dir = Path(args.out_dir)
    try:
        report = run_benchmark(
            repo=repo,
            tasks=tasks,
            runner=runner,
            runs=args.runs,
            budget_tokens=args.budget,
            max_turns=args.max_turns,
            use_cache=args.use_cache,
            use_focus=args.use_focus,
            anonymize=args.anonymize,
            out_dir=out_dir,
            progress_callback=None if args.quiet else _cli_progress,
            isolate_cli_map=args.isolate_map,
            pricing=pricing,
            stale_ref=args.stale_ref,
        )
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(_format_terminal_summary(report))
    print(f"Saved: {out_dir / 'benchmark_report.json'}")
    print(f"Saved: {out_dir / 'benchmark_report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
