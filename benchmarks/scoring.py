"""Compatibility shim re-exporting katopsis.benchmark.scoring."""

from katopsis.benchmark.scoring import (
    BenchmarkReport,
    TaskComparison,
    TaskSpec,
    TrialResult,
    aggregate_report,
    classify_verdict,
    load_tasks,
    render_report_markdown,
    score_answer,
)

__all__ = [
    "BenchmarkReport",
    "TaskComparison",
    "TaskSpec",
    "TrialResult",
    "aggregate_report",
    "classify_verdict",
    "load_tasks",
    "render_report_markdown",
    "score_answer",
]
