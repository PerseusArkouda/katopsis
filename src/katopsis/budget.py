from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from katopsis.discovery import is_auxiliary_path

DEFAULT_BUDGET_TOKENS = 10_000
DEFAULT_FOCUS_BUDGET_TOKENS = 4_500


@dataclass(frozen=True)
class BudgetPlan:
    budget_tokens: int
    max_chars: int
    detail_tier: str  # "full", "balanced", "hierarchical"
    tree_max_depth: int
    collapse_tests: bool
    max_symbol_files: int
    max_symbols_per_file: int
    max_routes: int
    max_hubs: int
    max_commits: int
    tree_max_entries: int = 25


def estimate_tokens(text: str) -> int:
    """Deterministic ~4 chars/token approximation for LLM context budgeting."""
    return max(1, (len(text) + 3) // 4)


def count_effective_files(files: list[Any]) -> int:
    """Count production source files so docs/examples/tests do not degrade detail_tier."""
    count = sum(
        1
        for f in files
        if not f.is_test
        and not f.is_config
        and f.language != "Markdown"
        and not is_auxiliary_path(f.rel_path)
    )
    return count if count > 0 else len(files)


def compute_budget_plan(total_files: int, budget_tokens: int) -> BudgetPlan:
    """Select an adaptive compression profile based on repo size and token budget."""
    budget_tokens = max(1000, budget_tokens)
    max_chars = budget_tokens * 4

    # Scale factor relative to default 10k-token budget
    scale = min(2.5, max(0.35, budget_tokens / 10_000))

    if total_files <= 60 and budget_tokens >= 4000:
        tier = "full"
        return BudgetPlan(
            budget_tokens=budget_tokens,
            max_chars=max_chars,
            detail_tier=tier,
            tree_max_depth=6,
            collapse_tests=False,
            max_symbol_files=max(10, int(45 * scale)),
            max_symbols_per_file=max(6, int(18 * scale)),
            max_routes=max(15, int(40 * scale)),
            max_hubs=10,
            max_commits=8,
            tree_max_entries=40,
        )

    if total_files <= 450 and budget_tokens >= 3000:
        tier = "balanced"
        return BudgetPlan(
            budget_tokens=budget_tokens,
            max_chars=max_chars,
            detail_tier=tier,
            tree_max_depth=4,
            collapse_tests=True,
            max_symbol_files=max(10, int(30 * scale)),
            max_symbols_per_file=max(5, int(10 * scale)),
            max_routes=max(12, int(35 * scale)),
            max_hubs=10,
            max_commits=6,
            tree_max_entries=20,
        )

    tier = "hierarchical"
    return BudgetPlan(
        budget_tokens=budget_tokens,
        max_chars=max_chars,
        detail_tier=tier,
        tree_max_depth=3,
        collapse_tests=True,
        max_symbol_files=max(8, int(20 * scale)),
        max_symbols_per_file=max(4, int(7 * scale)),
        max_routes=max(10, int(25 * scale)),
        max_hubs=12,
        max_commits=5,
        tree_max_entries=12,
    )