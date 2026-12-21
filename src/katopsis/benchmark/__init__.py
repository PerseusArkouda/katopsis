"""Zero-dependency paired A/B benchmark engine for evaluating Katopsis."""

from katopsis.benchmark.harness import CLI_RUNNERS, run_benchmark
from katopsis.benchmark.runners import (
    AgyCliRunner,
    AnthropicRunner,
    BaseRunner,
    ClaudeCliRunner,
    CodexCliRunner,
    GeminiRunner,
    MockRunner,
    OpenAIRunner,
    RunnerResult,
    build_runner,
    list_provider_models,
)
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
from katopsis.benchmark.task_gen import generate_auto_tasks
from katopsis.benchmark.tools import MAP_FILENAME, SKIP_DIRS, TOOL_SCHEMAS, RepoToolkit

__all__ = [
    "CLI_RUNNERS",
    "MAP_FILENAME",
    "SKIP_DIRS",
    "TOOL_SCHEMAS",
    "AgyCliRunner",
    "AnthropicRunner",
    "BaseRunner",
    "BenchmarkReport",
    "ClaudeCliRunner",
    "CodexCliRunner",
    "GeminiRunner",
    "MockRunner",
    "OpenAIRunner",
    "RepoToolkit",
    "RunnerResult",
    "TaskComparison",
    "TaskSpec",
    "TrialResult",
    "aggregate_report",
    "build_runner",
    "classify_verdict",
    "generate_auto_tasks",
    "list_provider_models",
    "load_tasks",
    "render_report_markdown",
    "run_benchmark",
    "score_answer",
]
